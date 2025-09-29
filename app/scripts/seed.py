from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, Iterable, Tuple

from app.database import Base, create_engine_from_url, create_session_factory
from app.repo import Repo
from app.settings import PermissionLevel, load_settings

SAMPLE_PERMISSIONS: Dict[str, Iterable[Tuple[str, str]]] = {
    "Vendas_Nacional.qvf": [
        ("+5581999999999", PermissionLevel.ADMIN.value),
        ("+5581988888888", PermissionLevel.NIVEL1.value),
        ("+5581977777777", PermissionLevel.NIVEL2.value),
    ],
    "Estoque_Regioes.qvf": [
        ("+5581966666666", PermissionLevel.NIVEL2.value),
        ("+5581955555555", PermissionLevel.NIVEL3.value),
    ],
}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = load_settings()

    engine = create_engine_from_url(settings.database_url)
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)

    qvf_dir = settings.qvf_dir_path
    if not qvf_dir.exists():
        logging.warning("Directory %s does not exist", qvf_dir)
        return

    qvf_files = sorted(qvf_dir.glob("*.qvf"))
    if not qvf_files:
        logging.warning("No QVF files found in %s", qvf_dir)
        return

    session = session_factory()
    repo = Repo(session)
    try:
        for qvf in qvf_files:
            panel = repo.get_or_create_panel(file_name=qvf.name, panel_name=qvf.stem)
            logging.info("Panel ensured: %s (id=%s)", panel.name, panel.id)
            for phone, raw_level in SAMPLE_PERMISSIONS.get(qvf.name, []):
                level = PermissionLevel.from_string(raw_level, default=PermissionLevel.NIVEL3)
                phone_obj = repo.get_or_create_phone(phone)
                repo.set_phone_permission(phone_obj, panel, level)
                logging.info("  Phone %s -> level %s", phone_obj.phone_e164, level.value)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    main()
