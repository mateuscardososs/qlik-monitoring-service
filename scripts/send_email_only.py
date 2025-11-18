# send_email_only.py
from __future__ import annotations

import argparse
import sys

import anyio

from app.settings import get_settings, load_settings
from webhook_gemini_whatsapp import send_email_notification, configure_logging


async def main() -> None:
    load_settings.cache_clear()
    settings = get_settings()
    configure_logging(settings)

    parser = argparse.ArgumentParser(
        description="Dispara um email de teste usando as configuracoes SMTP ativas."
    )
    parser.add_argument(
        "--to",
        default=settings.smtp_username,
        help="Destinatario (default: SMTP_USERNAME do .env)",
    )
    parser.add_argument(
        "--subject",
        default="Teste SMTP direto",
        help="Assunto do email (default: 'Teste SMTP direto')",
    )
    parser.add_argument(
        "--html",
        default="<b>Funcionou!</b>",
        help="HTML do corpo do email (default: '<b>Funcionou!</b>')",
    )

    args = parser.parse_args()

    try:
        result = await send_email_notification(
            to_email=args.to,
            subject=args.subject,
            body_html=args.html,
            context={},
            settings=settings,
        )
    except Exception as exc:
        print(f"Falha inesperada ao enviar: {exc}", file=sys.stderr)
        sys.exit(2)

    status = result.get("status")
    if status == "ok":
        print("Enviado com sucesso.")
        sys.exit(0)
    else:
        print(f"Envio falhou: {result}")
        sys.exit(1)


if __name__ == "__main__":
    anyio.run(main)
