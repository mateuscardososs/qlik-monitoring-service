from __future__ import annotations

import logging
import os
from typing import Dict, Iterable, List

import requests
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("webhook")


def _resolve_timeout(raw: str | None) -> float:
    try:
        value = float(raw) if raw is not None else 45.0
    except ValueError:
        value = 45.0
    return max(value, 1.0)


GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
REQUEST_TIMEOUT = _resolve_timeout(os.getenv("HTTP_TIMEOUT"))

WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "").strip()
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
WHATSAPP_API_BASE = os.getenv("WHATSAPP_API_BASE", "https://graph.facebook.com/v19.0")

if not GEMINI_API_KEY:
    logger.warning("GEMINI_API_KEY nao configurada; mensagens utilizarão fallback padrao.")

app = FastAPI(title="Webhook Gemini + WhatsApp")


def summarize_diff(diff: Dict[str, object]) -> List[str]:
    """Convert diff structure into human friendly bullet hints."""

    lines: List[str] = []
    for entry in diff.get("changed", []) or []:
        name = entry.get("filename")
        before = entry.get("before", {})
        after = entry.get("after", {})
        if not name:
            continue
        lines.append(
            f"{name}: size {before.get('file_size')} → {after.get('file_size')} | CRC {before.get('crc')} → {after.get('crc')}"
        )
    for entry in diff.get("added", []) or []:
        name = entry.get("filename")
        if name:
            lines.append(f"{name}: novo artefato interno")
    for entry in diff.get("removed", []) or []:
        name = entry.get("filename")
        if name:
            lines.append(f"{name}: removido do pacote")
    return lines


def build_prompt(panel: Dict[str, object], diff: Dict[str, object]) -> str:
    panel_name = panel.get("name") or panel.get("file_name") or "Painel"
    change_lines = summarize_diff(diff)
    if not change_lines:
        change_lines = ["Atualizações de artefatos internos do painel (manifest)."]
    formatted = "\n".join(f"- {line}" for line in change_lines)

    prompt = f"""
Você é um assistente de dados. Escreva um resumo executivo, curto (2–4 linhas), sobre as mudanças detectadas no painel "{panel_name}".

Regras:
- Linguagem clara e objetiva.
- Quando houver valores numéricos: "de → para" + percentual.
- Se forem mudanças de arquivos internos (manifest), descreva quais componentes mudaram (ex.: métricas, script de carga, metadados).

Mudanças:
{formatted}
"""
    return prompt.strip()


def call_gemini(prompt: str) -> str:
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY não configurada")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.3,
            "topK": 40,
            "topP": 0.95,
            "maxOutputTokens": 256,
        },
    }
    response = requests.post(url, json=body, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    data = response.json()
    try:
        return data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except (KeyError, IndexError, TypeError):
        raise RuntimeError("Resposta inesperada do Gemini")


def build_fallback_message(panel_name: str) -> str:
    return (
        f"Atualização detectada no painel '{panel_name}'. "
        "Resumo automático indisponível no momento."
    )


def send_whatsapp_text(to_e164: str, text: str) -> Dict[str, object]:
    if not (WHATSAPP_TOKEN and WHATSAPP_PHONE_NUMBER_ID):
        return {"status": "skipped_no_whatsapp_credentials"}

    url = f"{WHATSAPP_API_BASE.rstrip('/')}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to_e164,
        "type": "text",
        "text": {"body": text},
    }
    response = requests.post(url, headers=headers, json=payload, timeout=REQUEST_TIMEOUT)
    try:
        response.raise_for_status()
        message_id = response.json().get("messages", [{}])[0].get("id")
        return {"status": "ok", "id": message_id}
    except Exception as exc:
        logger.error("Erro ao enviar WhatsApp: %s", exc)
        return {"status": "error", "error": str(exc), "response": response.text}


@app.post("/enviar")
async def enviar(req: Request):
    try:
        payload = await req.json()
    except Exception as exc:  # pragma: no cover - FastAPI handles JSON errors
        raise HTTPException(status_code=400, detail="JSON inválido") from exc

    panel = payload.get("panel", {})
    diff = payload.get("diff", {})
    phones = payload.get("authorized_phones", []) or []
    instructions = payload.get("instrucoes")
    panel_name = panel.get("name") or panel.get("file_name") or "Painel"

    prompt = build_prompt(panel, diff)
    if instructions:
        prompt = prompt + "\n\nInstruções adicionais:\n" + str(instructions)

    try:
        message = call_gemini(prompt)
    except Exception as exc:
        logger.warning("Falha ao gerar texto com Gemini: %s", exc)
        message = build_fallback_message(panel_name)

    deliveries: List[Dict[str, object]] = []
    for record in phones:
        phone_number = record.get("phone_e164")
        if not phone_number:
            continue
        result = send_whatsapp_text(phone_number, message)
        deliveries.append({"to": phone_number, **result})

    delivered = [item for item in deliveries if item.get("status") == "ok"]
    failed = [item for item in deliveries if item.get("status") == "error"]
    skipped = [item for item in deliveries if item.get("status", "").startswith("skipped")]

    return {
        "status": "ok",
        "delivered": delivered,
        "failed": failed,
        "skipped": skipped,
        "preview_message": message,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8001)
