# app/scripts/settings.py
from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv


class PermissionLevel(str, Enum):
    """Permission levels ordered from lowest to highest privilege."""

    NIVEL3 = "nivel3"
    NIVEL2 = "nivel2"
    NIVEL1 = "nivel1"
    ADMIN = "admin"

    @property
    def weight(self) -> int:
        order = {
            PermissionLevel.NIVEL3: 0,
            PermissionLevel.NIVEL2: 1,
            PermissionLevel.NIVEL1: 2,
            PermissionLevel.ADMIN: 3,
        }
        return order[self]

    def allows(self, required: "PermissionLevel") -> bool:
        """Return True when the current level satisfies the required level."""
        return self.weight >= required.weight

    @classmethod
    def from_string(
        cls,
        value: Optional[str],
        *,
        default: "PermissionLevel" | None = None,
    ) -> "PermissionLevel":
        """Resolve a level from text, falling back to default when unknown."""
        if default is None:
            default = PermissionLevel.NIVEL3
        if not value:
            return default
        normalized = value.strip().lower()
        for member in cls:
            if member.value == normalized:
                return member
        return default


class WhatsAppProvider(str, Enum):
    CLOUD = "CLOUD"   # WhatsApp Cloud API (oficial)
    WAHA = "WAHA"     # WhatsApp HTTP API (self-hosted)

    @classmethod
    def from_string(cls, v: Optional[str], default: "WhatsAppProvider" = CLOUD) -> "WhatsAppProvider":
        if not v:
            return default
        v = v.strip().upper()
        return cls.WAHA if v == "WAHA" else cls.CLOUD


@dataclass(frozen=True)
class Settings:
    """Application settings resolved from the environment."""

    # Base (igual ao seu)
    database_url: str
    qvf_dir: Path
    gemini_webhook_url: str
    gemini_api_key: Optional[str]
    default_min_permission: PermissionLevel
    http_timeout: float

    # Observabilidade/ambiente
    tz: str
    log_level: str

    # WhatsApp (switch de provedor)
    whatsapp_provider: WhatsAppProvider
    destination_phone: Optional[str]

    # Cloud API (oficial)
    meta_api_base: str
    meta_api_version: str
    meta_permanent_token: Optional[str]
    meta_phone_number_id: Optional[str]
    whatsapp_template_name: str
    whatsapp_template_lang: str

    # WAHA (compatibilidade caso precise)
    waha_api_base: str
    waha_session: str
    waha_api_key: Optional[str]

    @property
    def qvf_dir_path(self) -> Path:
        """Return the resolved directory where QVF files reside."""
        return self.qvf_dir

    @property
    def is_cloud(self) -> bool:
        return self.whatsapp_provider == WhatsAppProvider.CLOUD

    @property
    def is_waha(self) -> bool:
        return self.whatsapp_provider == WhatsAppProvider.WAHA


def _resolve_qvf_dir(value: Optional[str]) -> Path:
    if value:
        return Path(value).expanduser()
    # padrão: ./app/scripts/dados (mesmo comportamento que você tinha)
    return Path(__file__).resolve().parent / "dados"


def _resolve_timeout(value: Optional[str]) -> float:
    try:
        candidate = float(value) if value is not None else 45.0
    except ValueError:
        candidate = 45.0
    return max(candidate, 1.0)


def _getenv_strip(name: str, default: Optional[str] = None) -> Optional[str]:
    v = os.getenv(name, default)
    return v.strip() if isinstance(v, str) else v


@lru_cache(maxsize=1)
def load_settings() -> Settings:
    """Load settings from environment variables with sensible defaults."""
    load_dotenv()

    # --- Base (iguais/compatíveis com o seu) ---
    database_url = _getenv_strip("DATABASE_URL", "sqlite:///./app.db")
    qvf_dir = _resolve_qvf_dir(_getenv_strip("QVF_DIR")).resolve()
    gemini_webhook_url = _getenv_strip("GEMINI_WEBHOOK_URL", "")
    gemini_api_key = _getenv_strip("GEMINI_API_KEY")
    default_level = PermissionLevel.from_string(
        _getenv_strip("DEFAULT_MIN_PERMISSION"),
        default=PermissionLevel.NIVEL3,
    )
    http_timeout = _resolve_timeout(_getenv_strip("HTTP_TIMEOUT"))

    # --- Ambiente/observabilidade ---
    tz = _getenv_strip("TZ", "America/Recife")
    log_level = _getenv_strip("LOG_LEVEL", "INFO")

    # --- Provedor WhatsApp ---
    whatsapp_provider = WhatsAppProvider.from_string(_getenv_strip("WHATSAPP_PROVIDER"), default=WhatsAppProvider.CLOUD)
    destination_phone = _getenv_strip("DESTINATION_PHONE")

    # --- Cloud API oficial ---
    meta_api_base = _getenv_strip("META_API_BASE", "https://graph.facebook.com")
    meta_api_version = _getenv_strip("META_API_VERSION", "v21.0")
    meta_permanent_token = _getenv_strip("META_PERMANENT_TOKEN")
    meta_phone_number_id = _getenv_strip("META_PHONE_NUMBER_ID")
    whatsapp_template_name = _getenv_strip("WHATSAPP_TEMPLATE_NAME", "qvf_update")
    whatsapp_template_lang = _getenv_strip("WHATSAPP_TEMPLATE_LANG", "pt_BR")

    # --- WAHA (mantém compatibilidade para quem alternar por .env) ---
    waha_api_base = _getenv_strip("WAHA_API_BASE", "http://waha:3000")
    waha_session   = _getenv_strip("WAHA_SESSION", "my_session")
    waha_api_key   = _getenv_strip("WAHA_API_KEY", "")

    return Settings(
        database_url=database_url,
        qvf_dir=qvf_dir,
        gemini_webhook_url=gemini_webhook_url,
        gemini_api_key=gemini_api_key if gemini_api_key else None,
        default_min_permission=default_level,
        http_timeout=http_timeout,
        tz=tz,
        log_level=log_level,
        whatsapp_provider=whatsapp_provider,
        destination_phone=destination_phone,
        meta_api_base=meta_api_base,
        meta_api_version=meta_api_version,
        meta_permanent_token=meta_permanent_token,
        meta_phone_number_id=meta_phone_number_id,
        whatsapp_template_name=whatsapp_template_name,
        whatsapp_template_lang=whatsapp_template_lang,
        waha_api_base=waha_api_base,
        waha_session=waha_session,
        waha_api_key=waha_api_key if waha_api_key else None,
    )
