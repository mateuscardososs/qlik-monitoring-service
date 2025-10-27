from __future__ import annotations

import os
import platform
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Optional

from dotenv import find_dotenv, load_dotenv # <--- Importar find_dotenv e load_dotenv
from pydantic import AnyUrl, Field, field_validator, ValidationError
from pydantic_settings import BaseSettings

# ... (resto das importações e classes como estão) ...
try:
    from pydantic_settings import SettingsConfigDict
except ImportError:
    from pydantic import ConfigDict as SettingsConfigDict  # type: ignore[no-redef]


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
    """Represents the supported WhatsApp providers."""

    CLOUD = "CLOUD"
    WAHA = "WAHA"

    @classmethod
    def from_string(cls, candidate: Optional[str], default: "WhatsAppProvider" = CLOUD) -> "WhatsAppProvider":
        if not candidate:
            return default
        candidate = candidate.strip().upper()
        return cls.WAHA if candidate == "WAHA" else cls.CLOUD


# Não chamamos load_dotenv aqui globalmente

class Settings(BaseSettings):
    """Application settings resolved from environment variables."""

    # Configuração Pydantic para carregar .env
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    database_url: str = Field(default="sqlite:///./app.db", alias="DATABASE_URL")
    qvf_dir: str = Field(default=r"\\serra14\Qlik_shared\Apps", alias="QVF_DIR")
    webhook_url: Optional[AnyUrl] = Field(default=None, alias="WEBHOOK_URL")
    scanner_token: str = Field(..., alias="SCANNER_TOKEN") # Obrigatório

    watch_mode: str = Field(default="polling", alias="WATCH_MODE")
    poll_interval: int = Field(default=10, alias="POLL_INTERVAL", ge=1) # Adicionado no .env
    log_format: str = Field(default="json", alias="LOG_FORMAT")

    gemini_api_key: Optional[str] = Field(default=None, alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-1.5-flash-latest", alias="GEMINI_MODEL") # Mantém este modelo por enquanto
    default_min_permission: PermissionLevel = Field(default=PermissionLevel.NIVEL3, alias="DEFAULT_MIN_PERMISSION")
    http_timeout: float = Field(default=45.0, alias="HTTP_TIMEOUT")
    tz: str = Field(default="America/Recife", alias="TZ")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    whatsapp_provider: WhatsAppProvider = Field(default=WhatsAppProvider.CLOUD, alias="WHATSAPP_PROVIDER")
    destination_phone: Optional[str] = Field(default=None, alias="DESTINATION_PHONE")

    meta_api_base: str = Field(default="https://graph.facebook.com", alias="META_API_BASE")
    meta_api_version: str = Field(default="v21.0", alias="META_API_VERSION")
    meta_permanent_token: Optional[str] = Field(default=None, alias="META_PERMANENT_TOKEN")
    meta_phone_number_id: Optional[str] = Field(default=None, alias="META_PHONE_NUMBER_ID")
    whatsapp_template_name: str = Field(default="qvf_update", alias="WHATSAPP_TEMPLATE_NAME")
    whatsapp_template_lang: str = Field(default="pt_BR", alias="WHATSAPP_TEMPLATE_LANG")

    smtp_host: Optional[str] = Field(default=None, alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT")
    smtp_username: Optional[str] = Field(default=None, alias="SMTP_USERNAME")
    smtp_password: Optional[str] = Field(default=None, alias="SMTP_PASSWORD")
    smtp_use_tls: bool = Field(default=True, alias="SMTP_USE_TLS")
    email_from_address: Optional[str] = Field(default=None, alias="EMAIL_FROM_ADDRESS")

    @field_validator("scanner_token", mode="before")
    @classmethod
    def _validate_token(cls, value: Optional[str]) -> str:
        candidate = (value or "").strip()
        if not candidate:
            raise ValueError("SCANNER_TOKEN must be set and cannot be empty.")
        return candidate

    @field_validator("watch_mode", mode="before")
    @classmethod
    def _normalize_watch_mode(cls, value: Optional[str]) -> str:
        candidate = (value or "polling").strip().lower()
        if candidate not in {"polling", "watchdog"}:
            raise ValueError("WATCH_MODE must be either 'polling' or 'watchdog'.")
        return candidate

    # ... (outros validadores como estão) ...
    @field_validator("log_format", mode="before")
    @classmethod
    def _normalize_log_format(cls, value: Optional[str]) -> str:
        candidate = (value or "json").strip().lower()
        if candidate not in {"json", "plain"}:
            raise ValueError("LOG_FORMAT must be either 'json' or 'plain'.")
        return candidate

    @field_validator(
        "gemini_api_key",
        "destination_phone",
        "meta_permanent_token",
        "meta_phone_number_id",
        "smtp_username", # Adicionado smtp_username
        "smtp_password", # Adicionado smtp_password
        "email_from_address", # Adicionado email_from_address
        mode="before",
    )
    @classmethod
    def _strip_optional(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None # Retorna None se a string for vazia após strip

    @field_validator("default_min_permission", mode="before")
    @classmethod
    def _ensure_permission(cls, value: Optional[str]) -> PermissionLevel:
        return PermissionLevel.from_string(value, default=PermissionLevel.NIVEL3)

    @field_validator("whatsapp_provider", mode="before")
    @classmethod
    def _ensure_provider(cls, value: Optional[str]) -> WhatsAppProvider:
        return WhatsAppProvider.from_string(value, default=WhatsAppProvider.CLOUD)

    @field_validator("http_timeout", mode="before")
    @classmethod
    def _ensure_timeout(cls, value: Optional[float]) -> float:
        try:
            candidate = float(value) if value is not None else 45.0
        except (TypeError, ValueError):
            candidate = 45.0
        return max(candidate, 1.0)


    def resolve_qvf_dir(self) -> Path:
        """Return the resolved directory where QVF files reside."""
        raw = (self.qvf_dir or "").strip()
        if not raw:
            raise ValueError("QVF_DIR must be configured.")

        system = platform.system().lower()
        # Remove a validação UNC vs Linux, pois pode causar problemas dependendo de como é montado
        # if raw.startswith("\\\\") and system != "windows":
        #     raise ValueError(...)

        if system == "windows":
            normalized = raw.replace("/", "\\")
            return Path(normalized)

        normalized = raw.replace("\\", "/")
        return Path(normalized)

    # ... (propriedades como estão) ...
    @property
    def qvf_dir_path(self) -> Path:
        """Backward compatible helper returning the resolved QVF directory."""
        return self.resolve_qvf_dir()

    @property
    def gemini_webhook_url(self) -> str:
        """Backward compatibility with older name used in the codebase."""
        return str(self.webhook_url or "")

    @property
    def is_cloud(self) -> bool:
        return self.whatsapp_provider == WhatsAppProvider.CLOUD

    @property
    def is_waha(self) -> bool:
        return self.whatsapp_provider == WhatsAppProvider.WAHA



@lru_cache(maxsize=1)
def load_settings() -> Settings:
    """Load settings (cached) ensuring .env is read and QVF dir exists."""
    # --- FORÇAR LEITURA DO .ENV ---
    # Procura pelo .env na pasta atual ou nas pastas pai
    # override=True garante que as variáveis do .env sobrescrevam as do ambiente, se existirem
    dotenv_path = find_dotenv()
    loaded = load_dotenv(dotenv_path, override=True)
    if loaded:
         print(f"INFO: Loaded .env file from: {dotenv_path}") # Log para saber qual .env foi carregado
    else:
         print("WARNING: .env file not found.")
    # --- FIM DA FORÇAGEM ---

    settings = Settings()
    try:
        qvf_dir = settings.resolve_qvf_dir()
        # Apenas verifica se o diretório existe, não tenta criar
        if not qvf_dir.is_dir():
             print(f"WARNING: QVF directory specified in .env does not exist: {qvf_dir}")
        # qvf_dir.mkdir(parents=True, exist_ok=True) # Remover mkdir
    except ValueError as e:
        print(f"ERROR: Invalid QVF_DIR configuration: {e}")
        # Considerar lançar a exceção ou sair se QVF_DIR for essencial
        # raise e
    os.environ.setdefault("TZ", settings.tz)
    return settings