from __future__ import annotations

import argparse
import logging
from pathlib import Path

from app.database import Base, create_engine_from_url, create_session_factory
from app.repo import Repo
from app.settings import PermissionLevel, load_settings


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Grant or update WhatsApp permissions for a panel.")
    parser.add_argument("--panel-file", required=True, help="Panel file name (e.g. Vendas.qvf)")
    parser.add_argument("--panel-name", help="Display name for the panel (defaults to file stem)")
    parser.add_argument("--phone", required=True, help="Phone number in E.164 format (e.g. +5581999990012)")
    parser.add_argument(
        "--permission",
        required=True,
        choices=[level.value for level in PermissionLevel],
        help="Permission level to grant",
    )
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = parse_args()
    settings = load_settings()

    engine = create_engine_from_url(settings.database_url)
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)

    session = session_factory()
    repo = Repo(session)

    try:
        panel = repo.get_or_create_panel(
            file_name=args.panel_file,
            panel_name=args.panel_name or Path(args.panel_file).stem,
        )
        phone = repo.get_or_create_phone(args.phone)
        level = PermissionLevel.from_string(args.permission, default=PermissionLevel.NIVEL3)
        repo.set_phone_permission(phone, panel, level)
        session.commit()
        logging.info(
            "Permissao atualizada: panel_id=%s file=%s phone=%s level=%s",
            panel.id,
            panel.file_name,
            phone.phone_e164,
            level.value,
        )
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    main()
