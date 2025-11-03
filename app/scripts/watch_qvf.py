from __future__ import annotations

import logging
import time
from pathlib import Path

# Importa database helpers
from app.database import init_engine
# Importa a função run_all de main
from app.main import configure_logging, run_all
# Importa configuracoes do scanner
from app.settings import Settings, load_settings

logger = logging.getLogger("watch_qvf")


# Carrega as settings no início para obter os parâmetros
try:
    load_settings.cache_clear()
    settings = load_settings()
    configure_logging(settings)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    TARGET_DIR = settings.resolve_qvf_dir()
    POLL_INTERVAL = settings.poll_interval # Usa o poll_interval do .env
    WATCH_MODE = settings.watch_mode
    # Inicializa a engine aqui
    init_engine(settings.database_url)
    logger.info(f"Configuração carregada. Modo: {WATCH_MODE}, Intervalo: {POLL_INTERVAL}s, Diretório: {TARGET_DIR}")
except Exception as e:
    logger.critical(f"Erro fatal ao carregar configurações: {e}. Encerrando.", exc_info=True)
    exit(1)


def _watch_with_watchdog(target_dir: Path) -> None:
    """Monitora o diretório usando 'watchdog' para eventos em tempo real."""
    try:
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer
    except ImportError:
        logger.error("Pacote 'watchdog' não instalado (pip install watchdog). A mudar para modo 'polling'.")
        # Chama o polling como fallback
        _watch_with_polling(target_dir, POLL_INTERVAL)
        return

    class QVFHandler(FileSystemEventHandler):
        def on_modified(self, event):
            """Chamado quando um arquivo é modificado."""
            if event.is_directory or not event.src_path: return
            # Filtra ficheiros .lock
            if event.src_path.lower().endswith(".lock"): return
            
            logger.info(f"Watchdog detetou modificação: {event.src_path}")
            try:
                # Passa o objeto settings para run_all
                run_all(settings=settings, target_files=[Path(event.src_path)])
            except Exception as e:
                logger.error(f"Erro ao processar evento (on_modified) para {event.src_path}: {e}", exc_info=True)

        def on_created(self, event):
            """Chamado quando um arquivo é criado."""
            if event.is_directory or not event.src_path: return
            if event.src_path.lower().endswith(".lock"): return
            
            logger.info(f"Watchdog detetou criação: {event.src_path}")
            try:
                # Passa o objeto settings para run_all
                run_all(settings=settings, target_files=[Path(event.src_path)])
            except Exception as e:
                logger.error(f"Erro ao processar evento (on_created) para {event.src_path}: {e}", exc_info=True)

    event_handler = QVFHandler()
    observer = Observer()
    observer.schedule(event_handler, str(target_dir), recursive=False) # Não recursivo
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
    """Monitora o diretório usando polling (verificação periódica)."""
    logger.info(f"Observando {target_dir} (modo polling, {interval}s)")
    try:
        while True:
            logger.info("Polling: executando varredura completa...")
            try:
                # Passa o objeto settings para run_all
                run_all(settings=settings)
            except Exception as e:
                logger.error(f"Erro durante o ciclo de polling: {e}", exc_info=True)
            
            logger.info(f"Polling: aguardando {interval} segundos...")
            time.sleep(interval)
    except KeyboardInterrupt:
        logger.info("Polling encerrado.")


def main():
    """Ponto de entrada do script de monitoramento contínuo."""
    if WATCH_MODE == "watchdog":
        _watch_with_watchdog(TARGET_DIR)
    else:
        _watch_with_polling(TARGET_DIR, POLL_INTERVAL)


if __name__ == "__main__":
    main()

