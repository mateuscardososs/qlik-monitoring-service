from .settings import settings

ROLES = settings.allowlist()

def role_of(phone: str) -> str | None:
    for role, phones in ROLES.items():
        if phone in phones:
            return role
    return None

def can_receive(phone: str, dashboard: str) -> bool:
    role = role_of(phone)
    if not role:
        return False
    if role == "ADMIN":
        return True
    if role == "MANAGER":
        # exemplo simples: managers recebem o dashboard "vendas"
        return dashboard in {"vendas", "financeiro"}
    if role == "SUBSCRIBER":
        # na POC, assinantes recebem só "vendas"
        return dashboard == "vendas"
    return False
