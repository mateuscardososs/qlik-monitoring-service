from __future__ import annotations

import os
import platform
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import AnyUrl, Field, field_validator
from pydantic_settings import BaseSettings

try:
    # Tenta importar da biblioteca pydantic-settings (preferencial)
    from pydantic_settings import SettingsConfigDict
except ImportError:
    # Fallback para pydantic v2 (se pydantic-settings não estiver instalado)
    from pydantic import ConfigDict as SettingsConfigDict  # type: ignore[no-redef]


class PermissionLevel(str, Enum):
    """Níveis de permissão ordenados do menor para o maior privilégio."""
    NIVEL3 = "nivel3"
    NIVEL2 = "nivel2"
    NIVEL1 = "nivel1"
    ADMIN = "admin"

    @property
    def weight(self) -> int:
        """Retorna um peso numérico para comparação de níveis."""
        order = {
            PermissionLevel.NIVEL3: 0,
            PermissionLevel.NIVEL2: 1,
            PermissionLevel.NIVEL1: 2,
            PermissionLevel.ADMIN: 3,
        }
        return order[self]

    def allows(self, required: "PermissionLevel") -> bool:
        """Retorna True se o nível atual satisfaz o nível requerido."""
        return self.weight >= required.weight

    @classmethod
    def from_string(
        cls, value: Optional[str], *, default: "PermissionLevel" | None = None
    ) -> "PermissionLevel":
        """Resolve um nível a partir de texto, com fallback para o padrão."""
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
    """Representa os provedores WhatsApp suportados."""
    CLOUD = "CLOUD"
    WAHA = "WAHA"  # Exemplo de outro provedor

    @classmethod
    def from_string(cls, candidate: Optional[str], default: "WhatsAppProvider" = CLOUD) -> "WhatsAppProvider":
        """Resolve o provedor a partir de texto, com fallback para CLOUD."""
        if not candidate:
            return default
        candidate = candidate.strip().upper()
        return cls.WAHA if candidate == "WAHA" else cls.CLOUD


class Settings(BaseSettings):
    """Configurações da aplicação resolvidas a partir de variáveis de ambiente."""
    # Configuração do Pydantic para carregar do .env
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", case_sensitive=False, extra="ignore"
    )

    # --- Configurações Centrais ---
    database_url: str = Field(default="sqlite:///./app.db", alias="DATABASE_URL")
    qvf_dir: str = Field(default=r"\\serra14\Qlik_shared\Apps", alias="QVF_DIR")
    webhook_url: Optional[AnyUrl] = Field(default=None, alias="WEBHOOK_URL")
    scanner_token: str = Field(..., alias="SCANNER_TOKEN") # Token obrigatório
    watch_mode: str = Field(default="polling", alias="WATCH_MODE") # 'polling' ou 'watchdog'
    log_format: str = Field(default="json", alias="LOG_FORMAT") # 'json' ou 'plain'
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    tz: str = Field(default="America/Recife", alias="TZ") # Timezone

    # --- Configurações Gemini ---
    gemini_api_key: Optional[str] = Field(default=None, alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-1.5-flash", alias="GEMINI_MODEL")
    http_timeout: float = Field(default=45.0, alias="HTTP_TIMEOUT") # Timeout para chamadas HTTP

    # --- Permissão Padrão ---
    default_min_permission: PermissionLevel = Field(default=PermissionLevel.NIVEL3, alias="DEFAULT_MIN_PERMISSION")

    # --- Configurações de E-mail (SMTP) ---
    smtp_host: Optional[str] = Field(default=None, alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT") # 587 (TLS) ou 465 (SSL)
    smtp_username: Optional[str] = Field(default=None, alias="SMTP_USERNAME")
    smtp_password: Optional[str] = Field(default=None, alias="SMTP_PASSWORD") # Idealmente, uma senha de aplicativo
    smtp_use_tls: bool = Field(default=True, alias="SMTP_USE_TLS") # Usar STARTTLS
    email_from_address: str = Field(default="noreply@appwpp.com", alias="EMAIL_FROM_ADDRESS") # Endereço remetente

    # --- Configurações WhatsApp ---
    whatsapp_provider: WhatsAppProvider = Field(default=WhatsAppProvider.CLOUD, alias="WHATSAPP_PROVIDER")
    destination_phone: Optional[str] = Field(default=None, alias="DESTINATION_PHONE") # Fallback
    # Específico para Cloud API (Meta)
    meta_api_base: str = Field(default="https://graph.facebook.com", alias="META_API_BASE")
    meta_api_version: str = Field(default="v21.0", alias="META_API_VERSION")
    meta_permanent_token: Optional[str] = Field(default=None, alias="META_PERMANENT_TOKEN")
    meta_phone_number_id: Optional[str] = Field(default=None, alias="META_PHONE_NUMBER_ID")
    whatsapp_template_name: str = Field(default="qvf_update", alias="WHATSAPP_TEMPLATE_NAME")
    whatsapp_template_lang: str = Field(default="pt_BR", alias="WHATSAPP_TEMPLATE_LANG")
    # Específico para WAHA (exemplo)
    waha_api_base: str = Field(default="http://waha:3000", alias="WAHA_API_BASE")
    waha_session: str = Field(default="my_session", alias="WAHA_SESSION")
    waha_api_key: Optional[str] = Field(default=None, alias="WAHA_API_KEY")

    # --- Validadores ---
    @field_validator("scanner_token", mode="before")
    @classmethod
    def _validate_token(cls, value: Optional[str]) -> str:
        """Valida que o token foi fornecido e não está vazio."""
        candidate = (value or "").strip()
        if not candidate:
            raise ValueError("SCANNER_TOKEN must be set and cannot be empty.")
        return candidate

    @field_validator("watch_mode", mode="before")
    @classmethod
    def _normalize_watch_mode(cls, value: Optional[str]) -> str:
        """Normaliza o modo de monitoramento para minúsculas."""
        candidate = (value or "polling").strip().lower()
        if candidate not in {"polling", "watchdog"}:
            raise ValueError("WATCH_MODE must be either 'polling' or 'watchdog'.")
        return candidate

    @field_validator("log_format", mode="before")
    @classmethod
    def _normalize_log_format(cls, value: Optional[str]) -> str:
        """Normaliza o formato de log para minúsculas."""
        candidate = (value or "json").strip().lower()
        if candidate not in {"json", "plain"}:
            raise ValueError("LOG_FORMAT must be either 'json' or 'plain'.")
        return candidate

    @field_validator(
        "gemini_api_key", "destination_phone", "meta_permanent_token",
        "meta_phone_number_id", "waha_api_key", "smtp_host", "smtp_username",
        "smtp_password",
        mode="before"
    )
    @classmethod
    def _strip_optional_string(cls, value: Optional[str]) -> Optional[str]:
        """Converte strings vazias ou com espaços em None."""
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None # Retorna None se a string limpa for vazia

    @field_validator("email_from_address", mode="before")
    @classmethod
    def _strip_required_string(cls, value: Optional[str]) -> str:
        """Garante que strings obrigatórias não sejam vazias após limpar espaços."""
        candidate = (value or "").strip()
        if not candidate:
             # Define um valor padrão se estiver vazio, ou levanta erro se preferir
            return "noreply@appwpp.com"
        return candidate

    @field_validator("default_min_permission", mode="before")
    @classmethod
    def _ensure_permission(cls, value: Optional[str]) -> PermissionLevel:
        """Converte string para o Enum PermissionLevel."""
        return PermissionLevel.from_string(value, default=PermissionLevel.NIVEL3)

    @field_validator("whatsapp_provider", mode="before")
    @classmethod
    def _ensure_provider(cls, value: Optional[str]) -> WhatsAppProvider:
        """Converte string para o Enum WhatsAppProvider."""
        return WhatsAppProvider.from_string(value, default=WhatsAppProvider.CLOUD)

    @field_validator("http_timeout", mode="before")
    @classmethod
    def _ensure_timeout(cls, value: Optional[float | str]) -> float:
        """Garante que o timeout seja um float positivo."""
        try:
            candidate = float(value) if value is not None else 45.0
        except (TypeError, ValueError):
            candidate = 45.0
        return max(candidate, 1.0) 


    def resolve_qvf_dir(self) -> Path:
        """Retorna o diretório QVF resolvido como um objeto Path."""
        raw = (self.qvf_dir or "").strip()
        if not raw:
            raise ValueError("QVF_DIR must be configured.")
        system = platform.system().lower()
        if raw.startswith("\\\\") and system != "windows":
            raise ValueError(
                "QVF_DIR points to a UNC path but the host is not Windows. "
                "Mount the share (e.g. /mnt/qvf) and set QVF_DIR to that mount point."
            )
        if system == "windows":
            normalized = raw.replace("/", "\\")
        else:
            normalized = raw.replace("\\", "/")
        path = Path(normalized)

        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return path

    @property
    def qvf_dir_path(self) -> Path:
        """Helper compatível com versões anteriores, retorna o diretório QVF."""
        return self.resolve_qvf_dir()

    @property
    def gemini_webhook_url(self) -> str:
        """Compatibilidade com nome antigo usado no código."""
        return str(self.webhook_url or "")

    @property
    def is_cloud(self) -> bool:
        """Verifica se o provedor WhatsApp é Cloud API."""
        return self.whatsapp_provider == WhatsAppProvider.CLOUD

    @property
    def is_waha(self) -> bool:
        """Verifica se o provedor WhatsApp é WAHA."""
        return self.whatsapp_provider == WhatsAppProvider.WAHA


@lru_cache(maxsize=1)
def load_settings() -> Settings:
    """Carrega as configurações (com cache) e garante que o diretório QVF exista."""
    settings = Settings()
    settings.resolve_qvf_dir()
    os.environ.setdefault("TZ", settings.tz)
    return settings

