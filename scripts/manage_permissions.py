from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from src.configs.settings import PermissionLevel, load_settings
from src.utils.database import create_all, get_session, init_engine
from src.utils.repo import Repo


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
    load_settings.cache_clear()
    settings = load_settings()

    init_engine(settings.database_url)
    create_all()

    session = get_session()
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
