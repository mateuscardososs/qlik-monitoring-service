from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, Iterable, Tuple

from configs.settings import PermissionLevel, load_settings
from utils.database import create_all, get_session, init_engine
from utils.repo import Repo

SAMPLE_PERMISSIONS: Dict[str, Iterable[Tuple[str, str]]] = {
    "Vendas_Nacional.qvf": [
        ("+5581999990012", PermissionLevel.ADMIN.value),
        ("+5581999990008", PermissionLevel.NIVEL1.value),
        ("+5581999990006", PermissionLevel.NIVEL2.value),
    ],
    "Estoque_Regioes.qvf": [
        ("+5581999990004", PermissionLevel.NIVEL2.value),
        ("+5581999990002", PermissionLevel.NIVEL3.value),
    ],
}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    load_settings.cache_clear()
    settings = load_settings()

    init_engine(settings.database_url)
    create_all()

    qvf_dir = settings.qvf_dir_path
    if not qvf_dir.exists():
        logging.warning("Directory %s does not exist", qvf_dir)
        return

    qvf_files = sorted(qvf_dir.glob("*.qvf"))
    if not qvf_files:
        logging.warning("No QVF files found in %s", qvf_dir)
        return

    session = get_session()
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
