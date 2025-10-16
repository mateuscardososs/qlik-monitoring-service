from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Iterable, Tuple

from app.main import run_all
from app.settings import load_settings

try:  # pragma: no cover - watchdog é opcional em runtime
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer
except ImportError:  # pragma: no cover
    FileSystemEventHandler = None  # type: ignore[assignment]
    Observer = None  # type: ignore[assignment]


def _snapshot(directory: Path) -> Tuple[Tuple[str, float], ...]:
    return tuple(sorted((p.name, p.stat().st_mtime) for p in directory.glob("*.qvf")))


def _run_pipeline(paths: Iterable[Path] | None = None) -> None:
    if paths:
        qvfs = {path.resolve() for path in paths if path.suffix.lower() == ".qvf"}
        if qvfs:
            run_all(qvfs)
            return
    run_all()


class QVFEventHandler(FileSystemEventHandler):  # pragma: no cover - requer watchdog ativo
    def __init__(self, directory: Path) -> None:
        super().__init__()
        self.directory = directory

    def on_any_event(self, event) -> None:  # type: ignore[override]
        if getattr(event, "is_directory", False):
            return
        candidate = Path(event.src_path)
        if candidate.suffix.lower() == ".qvf":
            logging.info("Evento detectado (%s) em %s", event.event_type, candidate)
            _run_pipeline([candidate])


def _watch_with_watchdog(target_dir: Path) -> None:  # pragma: no cover
    handler = QVFEventHandler(target_dir)
    observer = Observer()
    observer.schedule(handler, str(target_dir), recursive=False)
    observer.start()
    logging.info("Observando %s (modo watchdog)", target_dir)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        logging.info("Encerrando watcher (Ctrl+C)")
        observer.stop()
    observer.join()


def _watch_with_polling(target_dir: Path, interval: int) -> None:
    logging.info("Observando %s (modo polling, %ss)", target_dir, interval)
    last_state: Tuple[Tuple[str, float], ...] | None = None
    while True:
        try:
            state = _snapshot(target_dir)
        except OSError as exc:
            logging.error("Falha ao inspecionar diretório: %s", exc)
            time.sleep(interval)
            continue

        if state != last_state:
            logging.info("Mudança detectada, executando pipeline completo")
            _run_pipeline()
            last_state = state
        time.sleep(interval)


def main(interval: int = 30) -> None:
    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(message)s")
    settings = load_settings()
    target_dir = settings.resolve_qvf_dir()
    target_dir.mkdir(parents=True, exist_ok=True)

    _run_pipeline()

    watchdog_ready = settings.watch_mode == "watchdog" and Observer and FileSystemEventHandler
    if watchdog_ready:
        logging.info("Watchdog habilitado via ambiente")
        _watch_with_watchdog(target_dir)
    else:
        if settings.watch_mode == "watchdog":
            logging.warning("Watchdog solicitado porém indisponível; usando polling.")
        _watch_with_polling(target_dir, interval)


if __name__ == "__main__":
    main()
