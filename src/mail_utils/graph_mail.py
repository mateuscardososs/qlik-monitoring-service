# app/utils/graph_mail.py
from __future__ import annotations
import httpx
from typing import Dict, Any

from configs.settings import Settings


async def get_graph_token(settings: Settings) -> str:
    """
    Gera um access_token do Microsoft Graph usando client_credentials flow.
    """
    if not all([settings.graph_tenant_id, settings.graph_client_id, settings.graph_client_secret]):
        raise RuntimeError("GRAPH: credenciais incompletas (tenant_id, client_id, client_secret)")

    form = {
        "client_id": settings.graph_client_id,
        "client_secret": settings.graph_client_secret,
        "grant_type": "client_credentials",
        "scope": "https://graph.microsoft.com/.default",
    }

    token_url = f"https://login.microsoftonline.com/{settings.graph_tenant_id}/oauth2/v2.0/token"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(token_url, data=form)
        resp.raise_for_status()
        data = resp.json()

    token = (data.get("access_token") or "").strip()
    if not token:
        raise RuntimeError("GRAPH: token vazio retornado")
    return token


async def send_mail_via_graph(
    settings: Settings,
    to_email: str,
    subject: str,
    body_html: str,
    save_to_sent: bool = True,
) -> Dict[str, Any]:
    """
    Envia um email via Microsoft Graph usando a conta configurada em GRAPH_SENDER_UPN.
    """
    token = await get_graph_token(settings)

    url = f"{settings.graph_api_base.rstrip('/')}/{settings.graph_api_version}/users/{settings.graph_sender_upn}/sendMail"
    payload = {
        "message": {
            "subject": subject,
            "body": {"contentType": "HTML", "content": body_html},
            "toRecipients": [{"emailAddress": {"address": to_email}}],
        },
        "saveToSentItems": str(save_to_sent).lower(),
    }

    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code not in (200, 202):
            return {
                "status": "error",
                "http": resp.status_code,
                "response": resp.text[:300],
            }

    return {"status": "ok", "provider": "GRAPH"}
