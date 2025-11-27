from __future__ import annotations

import logging
import time
from pathlib import Path

from configs.settings import Settings, load_settings
from qlik.engine_client import QlikEngineClient
from qlik.notification_service import WebhookNotificationService
from qlik.scanner import configure_logging, run_all
from qlik.scheduler import run_scheduled_notifications
from utils.database import create_all, get_session, init_engine

logger = logging.getLogger("watch_qvf")

# Bootstrap global settings/engine client
try:
    load_settings.cache_clear()
    settings = load_settings()
    configure_logging(settings)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    engine_client = QlikEngineClient(settings)
    notification_service = WebhookNotificationService(settings)
    TARGET_DIR = settings.resolve_qvf_dir()
    POLL_INTERVAL = settings.poll_interval
    WATCH_MODE = settings.watch_mode
    init_engine(settings.database_url)
    if settings.environment.lower() != "prod":
        create_all()
    logger.info(
        f"Configuracao carregada. Modo: {WATCH_MODE}, Intervalo: {POLL_INTERVAL}s, Diretorio: {TARGET_DIR}"
    )
except Exception as e:  # pragma: no cover - bootstrap fatal
    logger.critical(f"Erro fatal ao carregar configuracoes: {e}. Encerrando.", exc_info=True)
    raise SystemExit(1)


def _watch_with_watchdog(target_dir: Path) -> None:
    try:
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer
    except ImportError:
        logger.error("Pacote 'watchdog' nao instalado (pip install watchdog). Mudando para modo 'polling'.")
        _watch_with_polling(target_dir, POLL_INTERVAL)
        return

    class QVFHandler(FileSystemEventHandler):
        def on_modified(self, event):
            if event.is_directory or not event.src_path:
                return
            if event.src_path.lower().endswith(".lock"):
                return
            logger.info(f"Watchdog detectou modificacao: {event.src_path}")
            try:
                run_all(
                    settings=settings,
                    target_files=[Path(event.src_path)],
                    engine_client=engine_client,
                    notification_service=notification_service,
                )
                run_scheduled_notifications(
                    settings=settings,
                    session_factory=get_session,
                    engine_client=engine_client,
                    notification_service=notification_service,
                )
            except Exception as e:
                logger.error(f"Erro ao processar evento (on_modified) para {event.src_path}: {e}", exc_info=True)

        def on_created(self, event):
            if event.is_directory or not event.src_path:
                return
            if event.src_path.lower().endswith(".lock"):
                return
            logger.info(f"Watchdog detectou criacao: {event.src_path}")
            try:
                run_all(
                    settings=settings,
                    target_files=[Path(event.src_path)],
                    engine_client=engine_client,
                    notification_service=notification_service,
                )
                run_scheduled_notifications(
                    settings=settings,
                    session_factory=get_session,
                    engine_client=engine_client,
                    notification_service=notification_service,
                )
            except Exception as e:
                logger.error(f"Erro ao processar evento (on_created) para {event.src_path}: {e}", exc_info=True)

    event_handler = QVFHandler()
    observer = Observer()
    observer.schedule(event_handler, str(target_dir), recursive=False)
    observer.start()
    logger.info(f"Observando {target_dir} (modo watchdog)")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("Encerrando observador watchdog...")
        observer.stop()
    observer.join()
    logger.info("Observador watchdog encerrado.")


def _watch_with_polling(target_dir: Path, interval: int) -> None:
    logger.info(f"Observando {target_dir} (modo polling, {interval}s)")
    try:
        while True:
            logger.info("Polling: executando varredura completa...")
            try:
                run_all(
                    settings=settings,
                    engine_client=engine_client,
                    notification_service=notification_service,
                )
                run_scheduled_notifications(
                    settings=settings,
                    session_factory=get_session,
                    engine_client=engine_client,
                    notification_service=notification_service,
                )
            except Exception as e:
                logger.error(f"Erro durante o ciclo de polling: {e}", exc_info=True)
            logger.info(f"Polling: aguardando {interval} segundos...")
            time.sleep(interval)
    except KeyboardInterrupt:
        logger.info("Polling encerrado.")


def main():
    if WATCH_MODE == "watchdog":
        _watch_with_watchdog(TARGET_DIR)
    else:
        _watch_with_polling(TARGET_DIR, POLL_INTERVAL)


if __name__ == "__main__":
    main()
