from __future__ import annotations

import platform
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import find_dotenv, load_dotenv
from pydantic import AnyUrl, Field, field_validator, model_validator
from pydantic_settings import BaseSettings

try:
    from pydantic_settings import SettingsConfigDict
except ImportError:  # pragma: no cover
    from pydantic import ConfigDict as SettingsConfigDict  # type: ignore[no-redef]


class PermissionLevel(str, Enum):
    """Níveis de permissão ordenados do menor para o maior privilégio."""

    NIVEL3 = "nivel3"
    NIVEL2 = "nivel2"
    NIVEL1 = "nivel1"
    ADMIN = "admin"

    @property
    def weight(self) -> int:
        return {
            self.NIVEL3: 0,
            self.NIVEL2: 1,
            self.NIVEL1: 2,
            self.ADMIN: 3,
        }[self]

    def allows(self, required: "PermissionLevel") -> bool:
        return self.weight >= required.weight

    @classmethod
    def from_string(
        cls, value: Optional[str], *, default: "PermissionLevel" | None = None
    ) -> "PermissionLevel":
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
    """Provedores WhatsApp suportados."""

    CLOUD = "CLOUD"
    WAHA = "WAHA"

    @classmethod
    def from_string(
        cls, candidate: Optional[str], default: "WhatsAppProvider" = CLOUD
    ) -> "WhatsAppProvider":
        if not candidate:
            return default
        candidate = candidate.strip().upper()
        return cls.WAHA if candidate == "WAHA" else cls.CLOUD


class Settings(BaseSettings):
    """Configurações da aplicação resolvidas de variáveis de ambiente e arquivo .env."""

    model_config = SettingsConfigDict(
        case_sensitive=False,
        extra="ignore",
        env_file_encoding="utf-8",
    )

    # Ambiente
    environment: str = Field(default="dev", alias="ENV")

    # Base de Dados e Caminhos
    database_url: str = Field(default="sqlite:///./app.db", alias="DATABASE_URL")
    qvf_dir: str = Field(default="", alias="QVF_DIR")
    webhook_url: Optional[AnyUrl] = Field(default=None, alias="WEBHOOK_URL")
    scanner_token: str = Field(..., alias="SCANNER_TOKEN")

    # Configurações do Scanner
    watch_mode: str = Field(default="polling", alias="WATCH_MODE")
    poll_interval: int = Field(default=30, alias="POLL_INTERVAL", ge=1)
    notification_dedup_window_minutes: int = Field(
        default=60,
        alias="NOTIFICATION_DEDUP_WINDOW_MINUTES",
        ge=1,
    )
    default_min_permission: PermissionLevel = Field(
        default=PermissionLevel.NIVEL3, alias="DEFAULT_MIN_PERMISSION"
    )

    # APIs Externas
    gemini_api_key: Optional[str] = Field(default=None, alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-2.5-flash", alias="GEMINI_MODEL")
    http_timeout: float = Field(default=45.0, alias="HTTP_TIMEOUT")

    # WhatsApp (Cloud API)
    whatsapp_provider: WhatsAppProvider = Field(
        default=WhatsAppProvider.CLOUD, alias="WHATSAPP_PROVIDER"
    )
    destination_phone: Optional[str] = Field(default=None, alias="DESTINATION_PHONE")
    meta_api_base: str = Field(default="https://graph.facebook.com", alias="META_API_BASE")
    meta_api_version: str = Field(default="v21.0", alias="META_API_VERSION")
    meta_permanent_token: Optional[str] = Field(default=None, alias="META_PERMANENT_TOKEN")
    meta_phone_number_id: Optional[str] = Field(default=None, alias="META_PHONE_NUMBER_ID")
    whatsapp_template_name: str = Field(default="qvf_update", alias="WHATSAPP_TEMPLATE_NAME")
    whatsapp_template_lang: str = Field(default="pt_BR", alias="WHATSAPP_TEMPLATE_LANG")

    # Qlik Engine API (QIX)
    qlik_host: str = Field(default="", alias="QLIK_HOST")
    qlik_port: int = Field(default=4747, alias="QLIK_PORT")
    qlik_xrfkey: str = Field(default="ABCDEFG123456789", alias="QLIK_XRFKEY")
    qlik_user_directory: Optional[str] = Field(default=None, alias="QLIK_USER_DIRECTORY")
    qlik_user_id: Optional[str] = Field(default=None, alias="QLIK_USER_ID")
    qlik_client_cert: Optional[str] = Field(default=None, alias="QLIK_CLIENT_CERT")
    qlik_client_key: Optional[str] = Field(default=None, alias="QLIK_CLIENT_KEY")
    qlik_root_cert: Optional[str] = Field(default=None, alias="QLIK_ROOT_CERT")
    qlik_verify_cert: bool = Field(default=False, alias="QLIK_VERIFY_CERT")

    # SMTP (E-mail)
    smtp_host: Optional[str] = Field(default=None, alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT")
    smtp_username: Optional[str] = Field(default=None, alias="SMTP_USERNAME")
    smtp_password: Optional[str] = Field(default=None, alias="SMTP_PASSWORD")
    smtp_use_tls: bool = Field(default=True, alias="SMTP_USE_TLS")
    email_from_address: Optional[str] = Field(default=None, alias="EMAIL_FROM_ADDRESS")

    # Ambiente e Logging
    tz: str = Field(default="America/Recife", alias="TZ")
    app_timezone: Optional[str] = Field(default=None, alias="APP_TIMEZONE")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    log_format: str = Field(default="json", alias="LOG_FORMAT")

    # Admin web interno
    admin_username: Optional[str] = Field(default=None, alias="ADMIN_USERNAME")
    admin_password: Optional[str] = Field(default=None, alias="ADMIN_PASSWORD")
    admin_secret_key: Optional[str] = Field(default=None, alias="ADMIN_SECRET_KEY")
    admin_cookie_secure: Optional[bool] = Field(default=None, alias="ADMIN_COOKIE_SECURE")

    def __init__(self, **values: object) -> None:
        # Carrega o .env uma vez, respeitando o CWD (útil pra rodar scripts)
        dotenv_path = find_dotenv(usecwd=True)
        if dotenv_path:
            load_dotenv(dotenv_path, override=False)
        else:
            load_dotenv(".env", override=False)
        super().__init__(**values)

    # --- Validadores / normalizações ---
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
            raise ValueError("WATCH_MODE must be 'polling' or 'watchdog'.")
        return candidate

    @field_validator("log_format", mode="before")
    @classmethod
    def _normalize_log_format(cls, value: Optional[str]) -> str:
        candidate = (value or "json").strip().lower()
        if candidate not in {"json", "plain"}:
            raise ValueError("LOG_FORMAT must be 'json' or 'plain'.")
        return candidate

    @field_validator(
        "gemini_api_key",
        "destination_phone",
        "meta_permanent_token",
        "meta_phone_number_id",
        "smtp_username",
        "smtp_password",
        "email_from_address",
        "admin_username",
        "admin_password",
        "admin_secret_key",
        mode="before",
    )
    @classmethod
    def _strip_optional(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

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
    def _ensure_timeout(cls, value: Optional[float | str]) -> float:
        try:
            candidate = float(value) if value is not None else 45.0
        except (TypeError, ValueError):
            candidate = 45.0
        return max(candidate, 1.0)

    # --- Propriedades e métodos auxiliares ---
    @property
    def qvf_dir_path(self) -> Path:
        raw = (self.qvf_dir or "").strip()
        if not raw:
            raise ValueError("QVF_DIR must be configured in .env")
        return Path(raw)

    def resolve_qvf_dir(self) -> Path:
        normalized = self.qvf_dir_path
        if platform.system() == "Windows":
            normalized = Path(str(normalized).replace("/", "\\"))
        else:
            normalized = Path(str(normalized).replace("\\", "/"))
        if not normalized.is_dir():
            print(
                f"--- WARNING (Settings): QVF directory specified does not exist: {normalized}"
            )
        return normalized

    @property
    def webhook_url_str(self) -> Optional[str]:
        # Facilita uso em httpx/requests sem precisar castar toda hora
        return str(self.webhook_url) if self.webhook_url else None

    @model_validator(mode="after")
    def _apply_smtp_defaults(self) -> "Settings":
        """
        Regras SMTP:
        - Se o host estiver vazio e o username for Hotmail/Outlook/Live/MSN, usar smtp-mail.outlook.com:587 + TLS.
        - Se EMAIL_FROM_ADDRESS não vier, usar o próprio SMTP_USERNAME.
        """
        username = (self.smtp_username or "").strip()
        host = (self.smtp_host or "").strip()
        domain_matches = username.lower().endswith(
            ("@hotmail.com", "@outlook.com", "@live.com", "@msn.com")
        )

        if not host and username:
            if domain_matches:
                self.smtp_host = "smtp-mail.outlook.com"
                self.smtp_port = 587
                self.smtp_use_tls = True

        # Garante porta/TLS padrão quando domínio é Microsoft (mesmo se host customizado)
        if domain_matches:
            self.smtp_port = int(self.smtp_port or 587)
            self.smtp_use_tls = True

        # Se não informou FROM, usa o próprio username como remetente
        if not (self.email_from_address or "").strip():
            self.email_from_address = username or None

        return self

    @model_validator(mode="after")
    def _resolve_app_timezone(self) -> "Settings":
        timezone_name = (self.app_timezone or self.tz or "America/Recife").strip()
        try:
            ZoneInfo(timezone_name)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("APP_TIMEZONE/TZ must contain a valid IANA timezone name.") from exc
        self.app_timezone = timezone_name
        self.tz = timezone_name
        return self


@lru_cache(maxsize=1)
def load_settings() -> Settings:
    """Carrega e mantém em cache uma instância de Settings."""
    return Settings()


def get_settings() -> Settings:
    """Alias compatível para FastAPI e scripts."""
    return load_settings()
