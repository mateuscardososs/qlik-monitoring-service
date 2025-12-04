from __future__ import annotations

import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from src.configs.settings import load_settings
from src.utils.database import init_db


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    load_settings.cache_clear()
    settings = load_settings()

    init_db(settings.database_url)

    logging.getLogger(__name__).info("Banco inicializado em %s", settings.database_url)


if __name__ == "__main__":
    main()
