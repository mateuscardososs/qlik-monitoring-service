from __future__ import annotations

from pathlib import Path
from typing import Generator

import pytest

import sys

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from utils.database import create_all, init_engine
from configs.settings import load_settings


def _reset_database_state() -> None:
    import utils.database as db_module

    engine = getattr(db_module, "_engine", None)
    if engine is not None:
        engine.dispose()
    db_module._engine = None  # type: ignore[attr-defined]
    db_module._SessionLocal = None  # type: ignore[attr-defined]


@pytest.fixture()
def test_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Path, None, None]:
    db_path = tmp_path / "test.db"
    qvf_dir = tmp_path / "qvf"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("QVF_DIR", str(qvf_dir))
    monkeypatch.setenv("WEBHOOK_URL", "http://localhost:8001/enviar")
    monkeypatch.setenv("SCANNER_TOKEN", "test-token")
    monkeypatch.setenv("LOG_FORMAT", "plain")
    monkeypatch.setenv("WATCH_MODE", "polling")
    monkeypatch.setenv("ADMIN_SECRET_KEY", "test-admin-secret-key")

    load_settings.cache_clear()
    _reset_database_state()

    settings = load_settings()
    settings.qvf_dir_path.mkdir(parents=True, exist_ok=True)
    init_engine(settings.database_url)
    create_all()

    yield settings.qvf_dir_path

    _reset_database_state()
    load_settings.cache_clear()
