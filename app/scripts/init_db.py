from __future__ import annotations

import logging

from app.database import init_db
from app.settings import load_settings


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    load_settings.cache_clear()
    settings = load_settings()

    init_db(settings.database_url)

    logging.getLogger(__name__).info("Banco inicializado em %s", settings.database_url)


if __name__ == "__main__":
    main()
