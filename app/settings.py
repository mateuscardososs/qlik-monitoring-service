import os
from pathlib import Path

try:
    # se tiver python-dotenv instalado, carrega o .env automaticamente
    from dotenv import load_dotenv  # type: ignore
    load_dotenv()
except Exception:
    pass

BASE_DIR = Path(__file__).resolve().parent.parent  # raiz do projeto

def _clean_host(h: str) -> str:
    if not h:
        return ""
    h = h.strip()
    for scheme in ("https://", "http://", "wss://", "ws://"):
        if h.lower().startswith(scheme):
            h = h[len(scheme):]
            break
    return h.strip("/")

class Settings:
    # ---------------- DB ----------------
    DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'local.db'}")

    # ---------------- Qlik ----------------
    QLIK_HOST_RAW = os.getenv("QLIK_HOST", "")
    QLIK_HOST = _clean_host(QLIK_HOST_RAW)  # só hostname, sem https:// e sem /
    QLIK_VPROXY = (os.getenv("QLIK_VPROXY", "") or "").strip().strip("/")
    QLIK_MOCK = str(os.getenv("QLIK_MOCK", "1")).lower() in ("1", "true", "yes", "y")

    XQLIK_USER = os.getenv("XQLIK_USER", "")

    # Certificados (podem ser absolutos ou relativos a QLIK_CERTS_DIR)
    QLIK_CERTS_DIR = os.getenv("QLIK_CERTS_DIR", str(BASE_DIR / "certs"))
    QLIK_CLIENT_CERT = os.getenv("QLIK_CLIENT_CERT", "client.pem")
    QLIK_CLIENT_KEY = os.getenv("QLIK_CLIENT_KEY", "client_key.pem")
    QLIK_ROOT_CERT = os.getenv("QLIK_ROOT_CERT", "root.pem")

    # paths absolutos resolvidos
    @property
    def CLIENT_CERT_PATH(self) -> str:
        p = Path(self.QLIK_CLIENT_CERT)
        return str(p if p.is_absolute() else Path(self.QLIK_CERTS_DIR) / p)

    @property
    def CLIENT_KEY_PATH(self) -> str:
        p = Path(self.QLIK_CLIENT_KEY)
        return str(p if p.is_absolute() else Path(self.QLIK_CERTS_DIR) / p)

    @property
    def ROOT_CERT_PATH(self) -> str:
        p = Path(self.QLIK_ROOT_CERT)
        return str(p if p.is_absolute() else Path(self.QLIK_CERTS_DIR) / p)

    # ---------------- WhatsApp ----------------
    WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "")
    WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")

settings = Settings()
