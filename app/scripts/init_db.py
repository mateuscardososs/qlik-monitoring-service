from __future__ import annotations

import logging

from app.database import create_engine_from_url, init_db
from app.settings import load_settings


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    settings = load_settings()

    engine = create_engine_from_url(settings.database_url)
    init_db(engine)

    logging.getLogger(__name__).info("Banco inicializado em %s", settings.database_url)


if __name__ == "__main__":
    main()
