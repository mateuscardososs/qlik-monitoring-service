from __future__ import annotations

import argparse
from typing import Optional

from app.settings import load_settings


def _mask_secret(value: Optional[str]) -> str:
    if not value:
        return "(not set)"
    if len(value) <= 6:
        return "***"
    return f"{value[:3]}***{value[-3:]}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Mostra os valores carregados do .env em runtime.")
    parser.add_argument(
        "--show-secrets",
        action="store_true",
        help="Mostra os segredos em texto puro (use apenas em ambientes seguros).",
    )
    args = parser.parse_args()

    load_settings.cache_clear()
    settings = load_settings()

    secrets = args.show_secrets

    rows = {
        "ENV": settings.environment,
        "DATABASE_URL": settings.database_url,
        "QVF_DIR": str(settings.qvf_dir_path),
        "WEBHOOK_URL": str(settings.webhook_url) if settings.webhook_url else "(not set)",
        "WATCH_MODE": settings.watch_mode,
        "HTTP_TIMEOUT": settings.http_timeout,
        "GEMINI_MODEL": settings.gemini_model,
        "GEMINI_API_KEY": settings.gemini_api_key if secrets else _mask_secret(settings.gemini_api_key),
        "META_PHONE_NUMBER_ID": settings.meta_phone_number_id if secrets else _mask_secret(settings.meta_phone_number_id),
        "META_PERMANENT_TOKEN": settings.meta_permanent_token if secrets else _mask_secret(settings.meta_permanent_token),
        "DESTINATION_PHONE": settings.destination_phone or "(not set)",
        "SMTP_HOST": settings.smtp_host or "(not set)",
        "SMTP_USERNAME": settings.smtp_username if secrets else _mask_secret(settings.smtp_username),
        "EMAIL_FROM_ADDRESS": settings.email_from_address or "(not set)",
        "LOG_LEVEL": settings.log_level,
        "LOG_FORMAT": settings.log_format,
    }

    print("--- Settings snapshot ---")
    for key, value in rows.items():
        print(f"{key:24}: {value}")


if __name__ == "__main__":
    main()
