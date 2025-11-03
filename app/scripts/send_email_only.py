from __future__ import annotations

import argparse
import sys
from pathlib import Path

import anyio

SCRIPT_DIR = Path(__file__).resolve().parent
SCRIPT_DIR.mkdir(parents=True, exist_ok=True)
init_file = SCRIPT_DIR / "__init__.py"
if not init_file.exists():
    init_file.write_text('"""Package initializer for app.scripts."""\n', encoding="utf-8")

if __package__ is None or __package__ == "":
    project_root = SCRIPT_DIR.parent.parent
    root_str = str(project_root)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)

from app.settings import get_settings  # noqa: E402
from webhook_gemini_whatsapp import send_email_notification  # noqa: E402


async def _dispatch(to_email: str) -> dict:
    settings = get_settings()
    return await send_email_notification(
        to_email=to_email,
        subject="Teste SMTP direto",
        body_html="<b>Funcionou!</b>",
        context={},
        settings=settings,
    )


async def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Dispara um email de teste usando o SMTP configurado no .env.")
    settings = get_settings()
    parser.add_argument("--to", default=settings.smtp_username, help="Destinatario do teste (default: SMTP_USERNAME).")
    args = parser.parse_args(argv)

    result = await _dispatch(args.to)
    if result.get("status") == "ok":
        print("✅ Enviado com sucesso.")
    else:
        print(f"❌ Envio falhou: {result}")


if __name__ == "__main__":
    anyio.run(main)
