import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

BASE_DIR = Path(__file__).resolve().parent.parent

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
    DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'local.db'}")

    QLIK_HOST_RAW = os.getenv("QLIK_HOST", "")
    QLIK_HOST = _clean_host(QLIK_HOST_RAW)
    QLIK_VPROXY = (os.getenv("QLIK_VPROXY", "") or "").strip().strip("/")
    QLIK_MOCK = str(os.getenv("QLIK_MOCK", "1")).lower() in ("1", "true", "yes", "y")

    XQLIK_USER = os.getenv("XQLIK_USER", "")

    QLIK_CERTS_DIR = os.getenv("QLIK_CERTS_DIR", str(BASE_DIR / "certs"))
    QLIK_CLIENT_CERT = os.getenv("QLIK_CLIENT_CERT", "client.pem")
    QLIK_CLIENT_KEY = os.getenv("QLIK_CLIENT_KEY", "client_key.pem")
    QLIK_ROOT_CERT = os.getenv("QLIK_ROOT_CERT", "root.pem")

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
