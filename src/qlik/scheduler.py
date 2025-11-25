from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from croniter import croniter
from sqlalchemy import select
from sqlalchemy.orm import Session

from configs.settings import PermissionLevel, Settings, load_settings
from qlik.qlik_client import CheckResult, calculate_sha256, compute_diff, extract_qvf_snapshot
from qlik.scanner import _build_payload, _get_authorized_contacts, configure_logging, notify_webhook
from utils.database import Panel, create_all, get_session, init_engine
from utils.repo import Repo

logger = logging.getLogger("scheduler")


def find_due_panels(session: Session) -> list[Panel]:
    """Encontra todos os painéis com agendamento vencido."""
    now = datetime.now(timezone.utc)
    due_panels: list[Panel] = []
    try:
        stmt = select(Panel).where(Panel.schedule_cron.isnot(None))
        scheduled_panels = session.execute(stmt).scalars().all()
        logger.info(f"Verificando {len(scheduled_panels)} painéis agendados...")

        for panel in scheduled_panels:
            try:
                if not panel.schedule_cron:
                    continue
                cron = croniter(panel.schedule_cron, now)
                prev_run_time = cron.get_prev(datetime)
                should_run_now = prev_run_time <= now
                already_sent = (
                    panel.last_scheduled_notification_at is not None
                    and prev_run_time <= panel.last_scheduled_notification_at
                )

                if should_run_now and not already_sent:
                    logger.info(
                        f"Painel '{panel.name}' (ID: {panel.id}) agendado (Prev: {prev_run_time}, Last: {panel.last_scheduled_notification_at})."
                    )
                    due_panels.append(panel)
            except Exception as e:
                logger.error(
                    f"Erro ao verificar agendamento para painel ID {panel.id} ({panel.name}): {e}",
                    exc_info=True,
                )
    except Exception as e:
        logger.error(f"Erro ao buscar painéis agendados no banco de dados: {e}", exc_info=True)
    return due_panels


def process_and_notify_scheduled_panel(
    panel: Panel,
    settings: Settings,
    session_factory: Callable[[], Session],
) -> None:
    """Processa e notifica para um painel agendado."""
    log_context = {"panel_id": panel.id, "file_name": panel.file_name, "panel_name": panel.name}
    logger.info(f"Processando notificação agendada para '{panel.name}'", extra=log_context)

    session = session_factory()
    repo = Repo(session)
    full_path: Path | None = None
    try:
        full_path = settings.resolve_qvf_dir() / panel.file_name
        if not full_path.is_file():
            logger.error(f"Arquivo QVF não encontrado: {full_path}", extra=log_context)
            return

        current_hash = calculate_sha256(full_path)
        current_snapshot = extract_qvf_snapshot(full_path)
        previous_snapshot = repo.get_panel_snapshot(panel.id)
        diff = compute_diff(previous_snapshot, current_snapshot)

        authorized_contacts = _get_authorized_contacts(session_factory, panel.id, settings.default_min_permission)
        logger.info(f"Encontrados {len(authorized_contacts)} contactos autorizados", extra=log_context)

        panel_in_session = session.get(Panel, panel.id)
        if panel_in_session:
            panel_in_session.last_scheduled_notification_at = datetime.now(timezone.utc)
            session.commit()
            logger.info(
                f"Timestamp de 'last_scheduled' atualizado para {panel_in_session.last_scheduled_notification_at}",
                extra=log_context,
            )
        else:
            logger.error("Falha ao re-buscar painel na sessão para atualizar timestamp.")
            session.rollback()
            return

        if not authorized_contacts:
            logger.warning("Nenhum contacto autorizado encontrado, notificação ignorada", extra=log_context)
            return

        simulated_result = CheckResult(
            panel_id=panel.id,
            panel_name=panel.name,
            file_name=panel.file_name,
            sha256=current_hash,
            previous_snapshot=previous_snapshot,
            current_snapshot=current_snapshot,
            diff=diff,
            first_run=False,
            skip_notification=False,
        )

        payload = _build_payload(simulated_result, authorized_contacts)
        notify_webhook(settings, payload, log_context)
        logger.info(f"Notificação agendada para '{panel.name}' enviada para o webhook.", extra=log_context)

    except FileNotFoundError:
        logger.error(f"Arquivo QVF não encontrado no caminho final: {full_path}", extra=log_context)
        session.rollback()
    except Exception as e:
        logger.error(f"Falha ao processar painel agendado '{panel.name}': {e}", extra=log_context, exc_info=True)
        session.rollback()
    finally:
        session.close()


def run_scheduler_cycle(settings: Settings) -> None:
    """Executa um ciclo do agendador."""
    session_factory = get_session
    session = session_factory()
    try:
        due_panels = find_due_panels(session)
        for panel in due_panels:
            process_and_notify_scheduled_panel(panel, settings, session_factory)
    except Exception as e:
        logger.critical(f"Erro ao buscar painéis agendados: {e}", exc_info=True)
    finally:
        session.close()


def main() -> None:
    """Loop principal do agendador."""
    try:
        load_settings.cache_clear()
        settings = load_settings()
        configure_logging(settings)
        logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
        init_engine(settings.database_url)
        if settings.environment.lower() != "prod":
            create_all()
        logger.info(f"Agendador iniciado. Verificando a cada {settings.poll_interval} segundos...")
    except Exception as e:
        logger.critical(f"Erro FATAL ao carregar configurações no início do Scheduler: {e}. Encerrando.", exc_info=True)
        return

    sleep_interval = settings.poll_interval

    while True:
        try:
            run_scheduler_cycle(settings)
        except Exception as e:
            logger.critical(f"Erro crítico no loop do agendador: {e}", exc_info=True)

        logger.debug(f"Aguardando {sleep_interval} segundos para o próximo ciclo...")
        try:
            time.sleep(sleep_interval)
        except KeyboardInterrupt:
            logger.info("Agendador encerrando...")
            break


if __name__ == "__main__":
    main()
