from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from croniter import croniter
from sqlalchemy.orm import Session

from configs.settings import PermissionLevel, Settings, load_settings
from .notification_service import NotificationService, WebhookNotificationService
from .qlik_client import CheckResult
from .scanner import _build_payload, _get_authorized_contacts, configure_logging
from utils.database import Panel, PanelNotificationRule, PanelObject, create_all, get_session, init_engine
from utils.repo import Repo
from utils.system_status import finish_run, start_run

logger = logging.getLogger("scheduler")

FREQUENCY_DELTAS = {
    "daily": timedelta(days=1),
    "weekly": timedelta(days=7),
    "monthly": timedelta(days=30),
}


def _is_rule_due(rule: PanelNotificationRule, now: datetime) -> bool:
    if rule.interval_seconds is not None:
        if rule.last_sent_at is None:
            return True
        return now >= rule.last_sent_at + timedelta(seconds=rule.interval_seconds)

    if rule.frequency == "on_change_only":
        return False
    delta = FREQUENCY_DELTAS.get(rule.frequency)
    if delta is None:
        logger.warning(
            "Frequencia desconhecida no agendamento",
            extra={"panel_id": rule.panel_id, "frequency": rule.frequency},
        )
        return False
    if rule.last_sent_at is None:
        return True
    return now - rule.last_sent_at >= delta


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

    Usa croniter a partir do último envio; se nunca enviou, considera a janela
    de poll para não disparar de imediato fora do horário.
    """
    if not panel.schedule_cron:
        return False

    last_sent = _normalize_dt(panel.last_scheduled_notification_at)
    base = last_sent or (now - timedelta(seconds=poll_interval_seconds))

    try:
        iterator = croniter(panel.schedule_cron, base)
        next_run = iterator.get_next(datetime)
    except Exception:
        logger.warning(
            "Expressao cron invalida para painel; agendamento ignorado",
            extra={"panel_id": panel.id, "schedule_cron": panel.schedule_cron},
        )
        return False

    return now >= next_run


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
) -> None:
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
        return

    sha256 = repo.get_panel_hash(panel.id) or "scheduled"
    result = _build_scheduled_result(panel, repo, sha256, object_id=rule_object_id)
    payload = _build_payload(
        result,
        authorized_contacts,
        notification_channel=notification_channel,
        rule_object_id=rule_object_id,
    )

    service.send_scheduled(
        {"id": panel.id, "name": panel.name, "file_name": panel.file_name, "hash": sha256},
        schedule_meta,
        payload=payload,
        context=context,
    )

    panel.last_scheduled_notification_at = now
    repo.session.add(panel)
    repo.session.commit()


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
        # 1) Agendamentos cron (schedule_cron no Panel) - prioridade
        cron_panels = (
            session.query(Panel)
            .filter(Panel.schedule_cron.isnot(None))
            .filter(Panel.schedule_cron != "")
            .filter(Panel.is_active.is_(True))
            .all()
        )
        cron_handled_panels = set()
        for panel in cron_panels:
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
                )
                cron_handled_panels.add(panel.id)

        # 2) Regras antigas (panel_notification_rules) - usado quando não há cron
        rules_with_panels = repo.get_notification_rules()
        for rule, panel in rules_with_panels:
            if panel.id in cron_handled_panels:
                continue  # evita disparo duplo quando cron está configurado
            context = {"panel_id": panel.id, "panel_name": panel.name, "file_name": panel.file_name}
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
            payload = _build_payload(
                result,
                authorized_contacts,
                notification_channel=getattr(rule, "channel", None),
                rule_object_id=rule_object_id,
            )

            service.send_scheduled(
                {"id": panel.id, "name": panel.name, "file_name": panel.file_name, "hash": sha256},
                {"frequency": rule.frequency},
                payload=payload,
                context=context,
            )

            rule.last_sent_at = now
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
