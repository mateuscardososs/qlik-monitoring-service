import httpx
from .settings import settings

BASE = "https://graph.facebook.com/v21.0"

async def send_text(to_e164: str, body: str):
    """
    Envia mensagem de texto via WhatsApp Cloud API (async).
    """
    if not settings.WHATSAPP_TOKEN or not settings.WHATSAPP_PHONE_NUMBER_ID:
        return {"status": "disabled", "detail": "Configure WHATSAPP_TOKEN e WHATSAPP_PHONE_NUMBER_ID no .env"}

    url = f"{BASE}/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
    payload = {
        "messaging_product": "whatsapp",
        "to": to_e164,
        "type": "text",
        "text": {"body": body}
    }
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            url,
            headers={
                "Authorization": f"Bearer {settings.WHATSAPP_TOKEN}",
                "Content-Type": "application/json"
            },
            json=payload
        )
        r.raise_for_status()
        return r.json()


def send_text_sync(to_e164: str, body: str):
    """
    Versão síncrona (útil dentro de endpoints def ...).
    """
    if not settings.WHATSAPP_TOKEN or not settings.WHATSAPP_PHONE_NUMBER_ID:
        return {"status": "disabled", "detail": "Configure WHATSAPP_TOKEN e WHATSAPP_PHONE_NUMBER_ID no .env"}

    url = f"{BASE}/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
    payload = {
        "messaging_product": "whatsapp",
        "to": to_e164,
        "type": "text",
        "text": {"body": body}
    }
    with httpx.Client(timeout=30) as client:
        r = client.post(
            url,
            headers={
                "Authorization": f"Bearer {settings.WHATSAPP_TOKEN}",
                "Content-Type": "application/json"
            },
            json=payload
        )
        r.raise_for_status()
        return r.json()
