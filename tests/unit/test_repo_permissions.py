from configs.settings import PermissionLevel
from utils.database import get_session
from utils.repo import Repo


def test_get_authorized_phones_filters_and_sorts(test_env):
    session = get_session()
    repo = Repo(session)

    panel = repo.get_or_create_panel(file_name="Painel.qvf", panel_name="Painel")

    admin = repo.get_or_create_phone("+5581999990012")
    nivel1 = repo.get_or_create_phone("+5581888888888")
    nivel3 = repo.get_or_create_phone("+5581777777777")

    repo.set_phone_permission(admin, panel, PermissionLevel.ADMIN)
    repo.set_phone_permission(nivel1, panel, PermissionLevel.NIVEL1)
    repo.set_phone_permission(nivel3, panel, PermissionLevel.NIVEL3)

    session.commit()

    authorized = repo.get_authorized_phones(panel.id, PermissionLevel.NIVEL2)

    numbers = [entry["phone_e164"] for entry in authorized]
    assert numbers == [admin.phone_e164, nivel1.phone_e164]
    levels = [entry["permission_level"] for entry in authorized]
    assert levels == [PermissionLevel.ADMIN.value, PermissionLevel.NIVEL1.value]

    session.close()
