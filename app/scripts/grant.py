from __future__ import annotations

from app.database import create_all, get_session, init_engine
from app.repo import Repo
from app.settings import PermissionLevel, load_settings

NUMBERS = ["+5581999990012", "+5581888888888"]
LEVEL = PermissionLevel.NIVEL3
FILE_NAME = "Dashboard.qvf"


def main() -> None:
    load_settings.cache_clear()
    settings = load_settings()
    init_engine(settings.database_url)
    create_all()
    session = get_session()
    repo = Repo(session)
    try:
        panel = repo.get_or_create_panel(file_name=FILE_NAME, panel_name=FILE_NAME.rsplit(".", 1)[0])
        for number in NUMBERS:
            phone = repo.get_or_create_phone(number)
            repo.set_phone_permission(phone, panel, LEVEL)
            print(f"OK: {number} -> panel {panel.id} ({FILE_NAME}) as {LEVEL.value}")
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    main()
