import httpx
from .settings import settings

BASE = "https://graph.facebook.com/v21.0"

async def send_text(to_e164: str, body: str):
    url = f"{BASE}/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
    payload = {
        "messaging_product": "whatsapp",
        "to": to_e164,
        "type": "text",
        "text": {"body": body}
    }
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(url, headers={
            "Authorization": f"Bearer {settings.WHATSAPP_TOKEN}",
            "Content-Type": "application/json"
        }, json=payload)
        r.raise_for_status()
        return r.json()
