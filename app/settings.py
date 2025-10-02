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


@dataclass(frozen=True)
class Settings:
    """Application settings resolved from the environment."""

    database_url: str
    qvf_dir: Path
    gemini_webhook_url: str
    gemini_api_key: Optional[str]
    default_min_permission: PermissionLevel
    http_timeout: float

    @property
    def qvf_dir_path(self) -> Path:
        """Return the resolved directory where QVF files reside."""

        return self.qvf_dir


def _resolve_qvf_dir(value: Optional[str]) -> Path:
    if value:
        return Path(value).expanduser()
    return Path(__file__).resolve().parent / "dados"


def _resolve_timeout(value: Optional[str]) -> float:
    try:
        candidate = float(value) if value is not None else 45.0
    except ValueError:
        candidate = 45.0
    return max(candidate, 1.0)


@lru_cache(maxsize=1)
def load_settings() -> Settings:
    """Load settings from environment variables with sensible defaults."""

    load_dotenv()
    database_url = os.getenv("DATABASE_URL", "sqlite:///./app.db")
    qvf_dir = _resolve_qvf_dir(os.getenv("QVF_DIR")).resolve()
    gemini_webhook_url = os.getenv("GEMINI_WEBHOOK_URL", "").strip()
    gemini_api_key = os.getenv("GEMINI_API_KEY")
    default_level = PermissionLevel.from_string(
        os.getenv("DEFAULT_MIN_PERMISSION"),
        default=PermissionLevel.NIVEL3,
    )
    http_timeout = _resolve_timeout(os.getenv("HTTP_TIMEOUT"))

    return Settings(
        database_url=database_url,
        qvf_dir=qvf_dir,
        gemini_webhook_url=gemini_webhook_url,
        gemini_api_key=gemini_api_key.strip() if gemini_api_key else None,
        default_min_permission=default_level,
        http_timeout=http_timeout,
    )
