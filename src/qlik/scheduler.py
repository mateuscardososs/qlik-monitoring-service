from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from croniter import croniter
from sqlalchemy.orm import Session

from configs.settings import PermissionLevel, Settings, load_settings
from .engine_client import QlikEngineClient
from .notification_service import NotificationService, WebhookNotificationService
from .qlik_client import CheckResult
from .scanner import _build_payload, _get_authorized_contacts, configure_logging
from .semantic_diff import compute_semantic_diff
from .semantic_snapshot import capture_semantic_snapshot, resolve_dynamic_filter_tokens
from .notification_timing import is_rule_due as _is_rule_due, next_rule_run, rule_reference_period
from utils.database import Panel, PanelNotificationRule, PanelObject, create_all, get_session, init_engine
from utils.notification_control import automatic_pause_reason, get_notification_control
from utils.repo import Repo
from utils.system_status import finish_run, start_run

logger = logging.getLogger("scheduler")

def _build_scheduled_result(panel: Panel, repo: Repo, sha256: str, object_id: str | None = None) -> CheckResult:
    """Cria um CheckResult artificial para reusar o payload do webhook."""
    current_snapshot = repo.get_panel_snapshot(panel.id) or {}
    if object_id and isinstance(current_snapshot.get("manifest"), list):
        current_snapshot = {
            **current_snapshot,
            "manifest": [
                item
                for item in current_snapshot.get("manifest", [])
                if isinstance(item, dict) and str(item.get("id") or item.get("filename") or "") == object_id
            ],
        }
    empty_diff: dict[str, list[dict]] = {"added": [], "removed": [], "changed": []}
    return CheckResult(
        panel_id=panel.id,
        panel_name=panel.name,
        file_name=panel.file_name,
        sha256=sha256,
        previous_snapshot=current_snapshot,
        current_snapshot=current_snapshot,
        diff=empty_diff,
        first_run=False,
        skip_notification=False,
    )


def _normalize_dt(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _is_cron_due(panel: Panel, now: datetime, poll_interval_seconds: int) -> bool:
    """
    Verifica se o painel deve disparar via schedule_cron.

    Considera apenas a ocorrência dentro da janela atual de polling. Execuções
    perdidas durante indisponibilidade não são recuperadas automaticamente,
    evitando rajadas quando o serviço volta ou quando um envio falha.
    """
    if not panel.schedule_cron:
        return False

    try:
        iterator = croniter(panel.schedule_cron, now + timedelta(seconds=1))
        scheduled_at = iterator.get_prev(datetime)
    except Exception:
        logger.warning(
            "Expressao cron invalida para painel; agendamento ignorado",
            extra={"panel_id": panel.id, "schedule_cron": panel.schedule_cron},
        )
        return False

    if scheduled_at.tzinfo is None:
        scheduled_at = scheduled_at.replace(tzinfo=now.tzinfo or timezone.utc)
    window_start = now - timedelta(seconds=max(int(poll_interval_seconds), 1))
    if scheduled_at < window_start:
        return False

    last_sent = _normalize_dt(panel.last_scheduled_notification_at)
    return last_sent is None or last_sent < scheduled_at


def _send_scheduled_notification(
    panel: Panel,
    repo: Repo,
    service: NotificationService,
    settings: Settings,
    now: datetime,
    *,
    schedule_meta: dict[str, str],
    notification_channel: str | None = None,
    rule_object_id: str | None = None,
    notification_rule_id: int | None = None,
    reference_period: str | None = None,
) -> bool:
    context = {"panel_id": panel.id, "panel_name": panel.name, "file_name": panel.file_name}

    min_level = PermissionLevel.from_string(
        getattr(panel, "min_permission_level", None),
        default=settings.default_min_permission,
    )
    authorized_contacts = _get_authorized_contacts(
        get_session, panel.id, min_level
    )
    if not authorized_contacts:
        logger.warning(
            "Nenhum contacto autorizado para envio agendado",
            extra=context,
        )
        return False

    sha256 = repo.get_panel_hash(panel.id) or "scheduled"
    result = _build_scheduled_result(panel, repo, sha256, object_id=rule_object_id)
    semantic_snapshot = None
    semantic_diff = None
    if panel.qlik_app_id:
        previous_semantic = repo.get_semantic_snapshot(panel.id)
        semantic_snapshot = capture_semantic_snapshot(panel.id, QlikEngineClient(settings))
        semantic_diff = compute_semantic_diff(previous_semantic, semantic_snapshot)
        repo.upsert_semantic_snapshot(panel.id, semantic_snapshot)
        repo.session.commit()
    resolved_filters = resolve_dynamic_filter_tokens(panel.filter_config or {})
    payload = _build_payload(
        result,
        authorized_contacts,
        semantic_snapshot=semantic_snapshot,
        semantic_diff=semantic_diff,
        notification_channel=notification_channel,
        rule_object_id=rule_object_id,
        notification_rule_id=notification_rule_id,
        reference_period=reference_period,
        trigger_type="scheduled",
        filter_config=panel.filter_config,
        resolved_filter_config=resolved_filters,
        applied_selections=resolved_filters.get("selections") or [],
    )

    sent = service.send_scheduled(
        {"id": panel.id, "name": panel.name, "file_name": panel.file_name, "hash": sha256},
        schedule_meta,
        payload=payload,
        context=context,
    )
    if sent is not False:
        panel.last_scheduled_notification_at = now
        repo.session.add(panel)
        repo.session.commit()
        return True
    logger.error("Webhook rejeitou notificacao agendada; ultimo envio nao foi atualizado", extra=context)
    return False


def run_scheduled_notifications(
    settings: Settings,
    session_factory: Callable[[], "Session"] = get_session,
    engine_client: Optional[object] = None,  # kept for assinatura compatível
    notification_service: Optional[NotificationService] = None,
) -> None:
    """Processa notificacoes agendadas segundo panel_notification_rules."""
    now = datetime.now(timezone.utc)
    poll_interval_seconds = int(getattr(settings, "poll_interval", 30) or 30)
    session = session_factory()
    repo = Repo(session)
    service = notification_service or WebhookNotificationService(settings)
    run_id = start_run("scheduler")
    run_status = "success"
    run_error = None
    try:
        control = get_notification_control(session)
        if control.notifications_paused:
            logger.info("Scheduler verificado, mas notificacoes automaticas estao pausadas globalmente")
            return

        # 1) Agendamentos cron (schedule_cron no Panel) - prioridade
        cron_panels = (
            session.query(Panel)
            .filter(Panel.schedule_cron.isnot(None))
            .filter(Panel.schedule_cron != "")
            .filter(Panel.is_active.is_(True))
            .all()
        )
        cron_handled_panels = {panel.id for panel in cron_panels}
        for panel in cron_panels:
            pause_reason = automatic_pause_reason(session, panel=panel)
            if pause_reason:
                logger.info(
                    "Agendamento cron verificado, mas painel esta pausado",
                    extra={"panel_id": panel.id, "pause_reason": pause_reason},
                )
                continue
            if _is_cron_due(panel, now, poll_interval_seconds):
                logger.info(
                    "Notificacao agendada (cron) disparada",
                    extra={"panel_id": panel.id, "schedule_cron": panel.schedule_cron},
                )
                _send_scheduled_notification(
                    panel,
                    repo,
                    service,
                    settings,
                    now,
                    schedule_meta={"schedule_cron": panel.schedule_cron},
                    reference_period=f"cron:{panel.schedule_cron}:{now:%Y-%m-%dT%H:%M}",
                )

        # 2) Regras antigas (panel_notification_rules) - usado quando não há cron
        rules_with_panels = repo.get_notification_rules()
        for rule, panel in rules_with_panels:
            if panel.id in cron_handled_panels:
                continue  # evita disparo duplo quando cron está configurado
            context = {"panel_id": panel.id, "panel_name": panel.name, "file_name": panel.file_name}
            rule.last_checked_at = now
            rule.next_run_at = next_rule_run(rule, now)
            pause_reason = automatic_pause_reason(session, panel=panel, rule=rule)
            if pause_reason:
                logger.info(
                    "Regra verificada, mas notificacao esta pausada",
                    extra={**context, "pause_reason": pause_reason},
                )
                session.commit()
                continue
            session.commit()
            rule_object_id = str(getattr(rule, "object_id", "") or "").strip() or None
            if rule_object_id:
                panel_object = (
                    session.query(PanelObject)
                    .filter(PanelObject.panel_id == panel.id)
                    .filter(PanelObject.object_id == rule_object_id)
                    .one_or_none()
                )
                if not panel_object or not panel_object.is_active:
                    logger.info(
                        "Regra agendada ignorada porque o objeto esta ausente ou inativo",
                        extra={**context, "object_id": rule_object_id},
                    )
                    continue
            if not _is_rule_due(rule, now):
                logger.info(
                    "Regra verificada, mas ainda nao esta vencida",
                    extra={**context, "last_sent_at": rule.last_sent_at, "next_run_at": rule.next_run_at},
                )
                session.commit()
                continue

            logger.info(
                "Notificacao agendada disparada",
                extra={"panel_id": panel.id, "frequency": rule.frequency},
            )

            min_level = PermissionLevel.from_string(
                getattr(panel, "min_permission_level", None),
                default=settings.default_min_permission,
            )
            authorized_contacts = _get_authorized_contacts(
                session_factory, panel.id, min_level
            )
            if not authorized_contacts:
                logger.warning(
                    "Nenhum contacto autorizado para envio agendado",
                    extra=context,
                )
                continue

            sha256 = repo.get_panel_hash(panel.id) or "scheduled"
            result = _build_scheduled_result(panel, repo, sha256, object_id=rule_object_id)
            semantic_snapshot = None
            semantic_diff = None
            if panel.qlik_app_id:
                previous_semantic = repo.get_semantic_snapshot(panel.id)
                semantic_snapshot = capture_semantic_snapshot(panel.id, QlikEngineClient(settings))
                semantic_diff = compute_semantic_diff(previous_semantic, semantic_snapshot)
                repo.upsert_semantic_snapshot(panel.id, semantic_snapshot)
                session.commit()
            resolved_filters = resolve_dynamic_filter_tokens(panel.filter_config or {})
            payload = _build_payload(
                result,
                authorized_contacts,
                semantic_snapshot=semantic_snapshot,
                semantic_diff=semantic_diff,
                notification_channel=getattr(rule, "channel", None),
                rule_object_id=rule_object_id,
                notification_rule_id=rule.panel_id,
                reference_period=rule_reference_period(rule, now),
                trigger_type="scheduled",
                filter_config=panel.filter_config,
                resolved_filter_config=resolved_filters,
                applied_selections=resolved_filters.get("selections") or [],
            )

            sent = service.send_scheduled(
                {"id": panel.id, "name": panel.name, "file_name": panel.file_name, "hash": sha256},
                {"frequency": rule.frequency},
                payload=payload,
                context=context,
            )

            if sent is not False:
                rule.last_sent_at = now
                rule.next_run_at = next_rule_run(rule, now)
            else:
                logger.error("Webhook rejeitou notificacao; last_sent_at nao foi atualizado", extra=context)
            session.commit()
    except Exception as exc:
        session.rollback()
        run_status = "error"
        run_error = str(exc)
        logger.error("Erro ao processar notificacoes agendadas: %s", exc, exc_info=True)
    finally:
        session.close()
        finish_run(run_id, run_status, run_error)


def main() -> None:
    """Loop standalone para executar apenas o agendador."""
    try:
        load_settings.cache_clear()
        settings = load_settings()
        configure_logging(settings)
        logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
        init_engine(settings.database_url)
        if settings.environment.lower() != "prod":
            create_all()
        logger.info(f"Scheduler iniciado. Checando a cada {settings.poll_interval} segundos...")
    except Exception as exc:  # pragma: no cover - bootstrap fatal
        logger.critical("Erro FATAL ao iniciar scheduler: %s", exc, exc_info=True)
        return

    sleep_interval = settings.poll_interval
    while True:
        try:
            run_scheduled_notifications(settings=settings, session_factory=get_session)
        except Exception as exc:  # pragma: no cover - loop fatal
            logger.critical("Erro critico no scheduler: %s", exc, exc_info=True)
        try:
            time.sleep(sleep_interval)
        except KeyboardInterrupt:
            logger.info("Scheduler encerrando...")
            break


if __name__ == "__main__":
    main()
