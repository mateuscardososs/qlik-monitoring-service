from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from api.admin_auth import seed_admin_user, validate_admin_configuration, verify_password
from api.webhook import app
from configs.settings import load_settings
from utils.database import AdminUser, get_session


def _settings(
    monkeypatch: pytest.MonkeyPatch,
    *,
    password: str,
    secret: str,
    environment: str = "prod",
    scanner_token: str = "Scanner-Token-Strong-2026-ABCD",
    cookie_secure: bool = True,
):
    monkeypatch.setenv("ADMIN_USERNAME", "admin-security-test")
    monkeypatch.setenv("ADMIN_PASSWORD", password)
    monkeypatch.setenv("ADMIN_SECRET_KEY", secret)
    monkeypatch.setenv("SCANNER_TOKEN", scanner_token)
    monkeypatch.setenv("ADMIN_COOKIE_SECURE", str(cookie_secure).lower())
    monkeypatch.setenv("ENV", environment)
    load_settings.cache_clear()
    return load_settings()


def test_production_rejects_weak_admin_secret(test_env, monkeypatch: pytest.MonkeyPatch):
    settings = _settings(
        monkeypatch,
        password="Strong-Admin-Password-2026!",
        secret="um-segredo-grande",
    )

    with pytest.raises(RuntimeError, match="ADMIN_SECRET_KEY"):
        validate_admin_configuration(settings)


def test_production_rejects_weak_admin_password(test_env, monkeypatch: pytest.MonkeyPatch):
    settings = _settings(
        monkeypatch,
        password="sua-senha",
        secret="Admin-Secret-Key-2026-Varied-ABCDEFGH",
    )

    with pytest.raises(RuntimeError, match="ADMIN_PASSWORD"):
        validate_admin_configuration(settings)


def test_production_rejects_insecure_cookie(test_env, monkeypatch: pytest.MonkeyPatch):
    settings = _settings(
        monkeypatch,
        password="Strong-Admin-Password-2026!",
        secret="Admin-Secret-Key-2026-Varied-ABCDEFGH",
        cookie_secure=False,
    )

    with pytest.raises(RuntimeError, match="ADMIN_COOKIE_SECURE"):
        validate_admin_configuration(settings)


def test_production_rejects_placeholder_scanner_token(test_env, monkeypatch: pytest.MonkeyPatch):
    settings = _settings(
        monkeypatch,
        password="Strong-Admin-Password-2026!",
        secret="Admin-Secret-Key-2026-Varied-ABCDEFGH",
        scanner_token="change-me-scanner-token",
    )

    with pytest.raises(RuntimeError, match="SCANNER_TOKEN"):
        validate_admin_configuration(settings)


def test_production_accepts_strong_admin_configuration(test_env, monkeypatch: pytest.MonkeyPatch):
    settings = _settings(
        monkeypatch,
        password="Strong-Admin-Password-2026!",
        secret="Admin-Secret-Key-2026-Varied-ABCDEFGH",
    )

    validate_admin_configuration(settings)


def test_lifespan_fails_closed_with_weak_production_secret(test_env, monkeypatch: pytest.MonkeyPatch):
    _settings(
        monkeypatch,
        password="Strong-Admin-Password-2026!",
        secret="um-segredo-grande",
    )

    with pytest.raises(RuntimeError, match="ADMIN_SECRET_KEY"):
        with TestClient(app):
            pass


def test_seed_updates_existing_admin_password(test_env, monkeypatch: pytest.MonkeyPatch):
    initial = _settings(
        monkeypatch,
        password="first-strong-password",
        secret="a" * 32,
        environment="dev",
    )
    seed_admin_user(initial)

    updated = _settings(
        monkeypatch,
        password="second-strong-password",
        secret="a" * 32,
        environment="dev",
    )
    seed_admin_user(updated)

    session = get_session()
    try:
        user = session.execute(
            select(AdminUser).where(AdminUser.username == updated.admin_username)
        ).scalar_one()
        assert verify_password("second-strong-password", user.password_hash)
        assert not verify_password("first-strong-password", user.password_hash)
    finally:
        session.close()
