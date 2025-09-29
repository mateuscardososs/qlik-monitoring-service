from __future__ import annotations

from app.database import Base, create_engine_from_url, create_session_factory
from app.repo import Repo
from app.settings import PermissionLevel, load_settings

NUMBERS = ["+5581999999999", "+5581888888888"]
LEVEL = PermissionLevel.NIVEL3
FILE_NAME = "Dashboard.qvf"


def main() -> None:
    settings = load_settings()
    engine = create_engine_from_url(settings.database_url)
    Base.metadata.create_all(engine)
    session = create_session_factory(engine)()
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
