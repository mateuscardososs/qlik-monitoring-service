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
    # garante que nao fica cache velho
    load_settings.cache_clear()
    settings: Settings = load_settings()

    # logging basico (usa configuracao central do projeto)
    configure_logging(settings)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)

    # engine client da Qlik e servico de notificacao
    engine_client = QlikEngineClient(settings)
    notification_service = WebhookNotificationService(settings)

    # configuracoes principais
    TARGET_DIR: Path = settings.resolve_qvf_dir()
    POLL_INTERVAL: int = settings.poll_interval
    WATCH_MODE: str = settings.watch_mode

    # inicializa engine do banco
    init_engine(settings.database_url)
    if settings.environment.lower() != "prod":
        # em dev, garante que as tabelas existem
        create_all()

    logger.info(
        "Configuracao carregada. Modo: %s, Intervalo: %ss, Diretorio: %s",
        WATCH_MODE,
        POLL_INTERVAL,
        TARGET_DIR,
    )
except Exception as e:  # pragma: no cover - bootstrap fatal
    logger.critical(
        "Erro fatal ao carregar configuracoes: %s. Encerrando.",
        e,
        exc_info=True,
    )
    raise SystemExit(1)


def _watch_with_watchdog(target_dir: Path) -> None:
    """
    Modo de observacao baseado em watchdog (event-driven).
    """
    try:
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer
    except ImportError:
        logger.error(
            "Pacote 'watchdog' nao instalado (pip install watchdog). "
            "Mudando para modo 'polling'."
        )
        _watch_with_polling(target_dir, POLL_INTERVAL)
        return

    class QVFHandler(FileSystemEventHandler):
        def _handle_file_event(self, event_path: str) -> None:
            if not event_path:
                return
            if event_path.lower().endswith(".lock"):
                return

            logger.info("Watchdog detectou evento em: %s", event_path)
            try:
                run_all(
                    settings=settings,
                    target_files=[Path(event_path)],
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
                logger.error(
                    "Erro ao processar evento para %s: %s",
                    event_path,
                    e,
                    exc_info=True,
                )

        def on_modified(self, event):
            if event.is_directory:
                return
            self._handle_file_event(event.src_path)

        def on_created(self, event):
            if event.is_directory:
                return
            self._handle_file_event(event.src_path)

    event_handler = QVFHandler()
    observer = Observer()
    observer.schedule(event_handler, str(target_dir), recursive=False)
    observer.start()
    logger.info("Observando %s (modo watchdog)", target_dir)

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("Encerrando observador watchdog...")
        observer.stop()
    observer.join()
    logger.info("Observador watchdog encerrado.")


def _watch_with_polling(target_dir: Path, interval: int) -> None:
    """
    Modo de observacao por polling (loop com sleep).
    """
    logger.info("Observando %s (modo polling, %ss)", target_dir, interval)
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
                logger.error("Erro durante o ciclo de polling: %s", e, exc_info=True)

            logger.info("Polling: aguardando %s segundos...", interval)
            time.sleep(interval)
    except KeyboardInterrupt:
        logger.info("Polling encerrado.")


def main() -> None:
    """
    Entry-point principal do watcher.
    """
    if WATCH_MODE == "watchdog":
        _watch_with_watchdog(TARGET_DIR)
    else:
        _watch_with_polling(TARGET_DIR, POLL_INTERVAL)


if __name__ == "__main__":
    main()
