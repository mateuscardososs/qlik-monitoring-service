from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Tuple

from app.main import run_all
from app.settings import load_settings


def _snapshot(directory: Path) -> Tuple[Tuple[str, float], ...]:
    return tuple(sorted((p.name, p.stat().st_mtime) for p in directory.glob("*.qvf")))


def main(interval: int = 30) -> None:
    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(message)s")
    settings = load_settings()
    target_dir = settings.qvf_dir_path
    target_dir.mkdir(parents=True, exist_ok=True)

    logging.info("Watching %s every %ss", target_dir.resolve(), interval)
    last_state: Tuple[Tuple[str, float], ...] | None = None
    while True:
        try:
            state = _snapshot(target_dir)
        except OSError as exc:
            logging.error("Failed to inspect directory: %s", exc)
            time.sleep(interval)
            continue

        if state != last_state:
            logging.info("Change detected, running pipeline")
            run_all()
            last_state = state
        time.sleep(interval)


if __name__ == "__main__":
    main()
