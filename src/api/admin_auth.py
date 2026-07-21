from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any

from fastapi import Cookie, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from configs.settings import Settings, get_settings
from utils.database import AdminUser, get_session

SESSION_COOKIE = "admin_session"
TOKEN_TTL_SECONDS = 60 * 60 * 12
HASH_ITERATIONS = 210_000
LOGIN_WINDOW_SECONDS = 60
LOGIN_MAX_ATTEMPTS = 5
_LOGIN_ATTEMPTS: dict[str, list[float]] = {}
_PLACEHOLDER_CREDENTIALS = {
    "admin",
    "password",
    "sua-senha",
    "um-segredo-grande",
    "change-me-admin-password",
    "change-me-admin-secret",
}


def _password_character_classes(value: str) -> int:
    return sum(
        (
            any(character.islower() for character in value),
            any(character.isupper() for character in value),
            any(character.isdigit() for character in value),
            any(not character.isalnum() for character in value),
        )
    )


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, HASH_ITERATIONS)
    return f"pbkdf2_sha256${HASH_ITERATIONS}${_b64encode(salt)}${_b64encode(digest)}"


def verify_password(password: str, password_hash: str) -> bool:
    try:
        algorithm, iterations_raw, salt_raw, digest_raw = password_hash.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(iterations_raw)
        salt = _b64decode(salt_raw)
        expected = _b64decode(digest_raw)
    except Exception:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def _secret(settings: Settings) -> str:
    if not settings.admin_secret_key:
        raise RuntimeError("ADMIN_SECRET_KEY must be set for the admin interface.")
    return settings.admin_secret_key


def validate_admin_configuration(settings: Settings) -> None:
    secret = _secret(settings)
    if settings.environment.lower() not in {"prod", "production"}:
        return

    username = settings.admin_username or ""
    password = settings.admin_password or ""
    scanner_token = settings.scanner_token or ""
    if not username:
        raise RuntimeError("ADMIN_USERNAME must be set in production.")
    if len(secret) < 32 or len(set(secret)) < 8 or secret.lower() in _PLACEHOLDER_CREDENTIALS:
        raise RuntimeError(
            "ADMIN_SECRET_KEY must contain at least 32 varied characters and must not use a placeholder in production."
        )
    if (
        len(password) < 14
        or password.lower() in _PLACEHOLDER_CREDENTIALS
        or password.lower().startswith("change-me")
        or password.lower() == username.lower()
        or _password_character_classes(password) < 3
    ):
        raise RuntimeError(
            "ADMIN_PASSWORD must contain at least 14 characters from at least three character classes and must not use a placeholder or the admin username in production."
        )
    if len(scanner_token) < 24 or len(set(scanner_token)) < 8 or scanner_token.lower().startswith("change-me"):
        raise RuntimeError(
            "SCANNER_TOKEN must contain at least 24 varied characters and must not use a placeholder in production."
        )
    if settings.admin_cookie_secure is False:
        raise RuntimeError("ADMIN_COOKIE_SECURE cannot be false in production.")


def create_session_token(username: str, settings: Settings) -> str:
    payload = {"sub": username, "exp": int(time.time()) + TOKEN_TTL_SECONDS, "nonce": secrets.token_urlsafe(12)}
    payload_raw = _b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signature = hmac.new(_secret(settings).encode("utf-8"), payload_raw.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_raw}.{_b64encode(signature)}"


def parse_session_token(token: str, settings: Settings) -> dict[str, Any] | None:
    try:
        payload_raw, signature_raw = token.split(".", 1)
        expected = hmac.new(_secret(settings).encode("utf-8"), payload_raw.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(_b64decode(signature_raw), expected):
            return None
        payload = json.loads(_b64decode(payload_raw).decode("utf-8"))
        if int(payload.get("exp") or 0) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def _cookie_secure(settings: Settings) -> bool:
    if settings.admin_cookie_secure is not None:
        return bool(settings.admin_cookie_secure)
    return settings.environment.lower() in {"prod", "production"}


def set_admin_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(settings),
        max_age=TOKEN_TTL_SECONDS,
    )


def clear_admin_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="lax")


def get_db_session():
    session = get_session()
    try:
        yield session
    finally:
        session.close()


def get_current_admin(
    admin_session: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db_session),
) -> AdminUser:
    if not admin_session:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    payload = parse_session_token(admin_session, settings)
    if not payload:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session")
    username = str(payload.get("sub") or "")
    user = db.execute(select(AdminUser).where(AdminUser.username == username)).scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Inactive admin")
    return user


def check_login_rate_limit(request: Request, username: str) -> None:
    client_host = request.client.host if request.client else "unknown"
    key = f"{client_host}:{username}"
    now = time.time()
    attempts = [ts for ts in _LOGIN_ATTEMPTS.get(key, []) if now - ts < LOGIN_WINDOW_SECONDS]
    if len(attempts) >= LOGIN_MAX_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Muitas tentativas de login. Aguarde um minuto e tente novamente.",
        )
    attempts.append(now)
    _LOGIN_ATTEMPTS[key] = attempts


def clear_login_rate_limit(request: Request, username: str) -> None:
    client_host = request.client.host if request.client else "unknown"
    _LOGIN_ATTEMPTS.pop(f"{client_host}:{username}", None)


def seed_admin_user(settings: Settings) -> None:
    if not settings.admin_username or not settings.admin_password:
        return
    _secret(settings)
    session = get_session()
    try:
        existing = session.execute(
            select(AdminUser).where(AdminUser.username == settings.admin_username)
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                AdminUser(
                    username=settings.admin_username,
                    password_hash=hash_password(settings.admin_password),
                )
            )
            session.commit()
        elif not verify_password(settings.admin_password, existing.password_hash):
            existing.password_hash = hash_password(settings.admin_password)
            session.commit()
    finally:
        session.close()
