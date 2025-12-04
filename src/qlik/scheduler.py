from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from sqlalchemy.orm import Session

from configs.settings import Settings, load_settings
from .notification_service import NotificationService, WebhookNotificationService
from .qlik_client import CheckResult
from .scanner import _build_payload, _get_authorized_contacts, configure_logging
from utils.database import Panel, PanelNotificationRule, create_all, get_session, init_engine
from utils.repo import Repo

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


def _build_scheduled_result(panel: Panel, repo: Repo, sha256: str) -> CheckResult:
    """Cria um CheckResult artificial para reusar o payload do webhook."""
    current_snapshot = repo.get_panel_snapshot(panel.id) or {}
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


def run_scheduled_notifications(
    settings: Settings,
    session_factory: Callable[[], "Session"] = get_session,
    engine_client: Optional[object] = None,  # kept for assinatura compatível
    notification_service: Optional[NotificationService] = None,
) -> None:
    """Processa notificacoes agendadas segundo panel_notification_rules."""
    now = datetime.now(timezone.utc)
    session = session_factory()
    repo = Repo(session)
    service = notification_service or WebhookNotificationService(settings)
    try:
        rules_with_panels = repo.get_notification_rules()
        for rule, panel in rules_with_panels:
            context = {"panel_id": panel.id, "panel_name": panel.name, "file_name": panel.file_name}
            if not _is_rule_due(rule, now):
                continue

            logger.info(
                "Notificacao agendada disparada",
                extra={"panel_id": panel.id, "frequency": rule.frequency},
            )

            authorized_contacts = _get_authorized_contacts(
                session_factory, panel.id, settings.default_min_permission
            )
            if not authorized_contacts:
                logger.warning(
                    "Nenhum contacto autorizado para envio agendado",
                    extra=context,
                )
                continue

            sha256 = repo.get_panel_hash(panel.id) or "scheduled"
            result = _build_scheduled_result(panel, repo, sha256)
            payload = _build_payload(result, authorized_contacts)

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
        logger.error("Erro ao processar notificacoes agendadas: %s", exc, exc_info=True)
    finally:
        session.close()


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
