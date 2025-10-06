from __future__ import annotations

import logging
import os
import time
from typing import Dict, List, Optional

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


# -------- Gemini --------
GEMINI_API_KEY = (os.getenv("GEMINI_API_KEY") or "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
REQUEST_TIMEOUT = _resolve_timeout(os.getenv("HTTP_TIMEOUT"))

# -------- Cloud API (aceita nomes novos e antigos) --------
META_API_BASE = os.getenv("META_API_BASE", os.getenv("WHATSAPP_API_BASE", "https://graph.facebook.com")).rstrip("/")
META_API_VERSION = os.getenv("META_API_VERSION", "v21.0").strip()
META_PERMANENT_TOKEN = (os.getenv("META_PERMANENT_TOKEN") or os.getenv("WHATSAPP_TOKEN") or "").strip()
META_PHONE_NUMBER_ID = (os.getenv("META_PHONE_NUMBER_ID") or os.getenv("WHATSAPP_PHONE_NUMBER_ID") or "").strip()

WHATSAPP_TEMPLATE_NAME = os.getenv("WHATSAPP_TEMPLATE_NAME", "qvf_update").strip()
WHATSAPP_TEMPLATE_LANG = os.getenv("WHATSAPP_TEMPLATE_LANG", "pt_BR").strip()
DESTINATION_PHONE = (os.getenv("DESTINATION_PHONE") or "").strip()

if not GEMINI_API_KEY:
    logger.warning("GEMINI_API_KEY nao configurada; mensagens utilizarão fallback padrao.")

app = FastAPI(title="Webhook Gemini + WhatsApp (Cloud API)")


# ===================== Helpers de Diff & Prompt =====================

def summarize_diff(diff: Dict[str, object]) -> List[str]:
    """Converte a estrutura de diff em bullets humanas."""
    lines: List[str] = []
    for entry in (diff.get("changed") or []):
        name = entry.get("filename")
        before = entry.get("before", {}) or {}
        after = entry.get("after", {}) or {}
        if not name:
            continue
        lines.append(
            f"{name}: size {before.get('file_size')} → {after.get('file_size')} | CRC {before.get('crc')} → {after.get('crc')}"
        )
    for entry in (diff.get("added") or []):
        name = entry.get("filename")
        if name:
            lines.append(f"{name}: novo artefato interno")
    for entry in (diff.get("removed") or []):
        name = entry.get("filename")
        if name:
            lines.append(f"{name}: removido do pacote")
    return lines


def build_prompt(panel: Dict[str, object], diff: Dict[str, object], extra: Optional[str] = None) -> str:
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
""".strip()

    if extra:
        prompt += f"\n\nInstruções adicionais:\n{extra}"
    return prompt


# ===================== Gemini =====================

def call_gemini(prompt: str) -> str:
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY não configurada")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.3, "topK": 40, "topP": 0.95, "maxOutputTokens": 256},
    }
    r = requests.post(url, json=body, timeout=REQUEST_TIMEOUT)
    r.raise_for_status()
    data = r.json()
    try:
        return data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except (KeyError, IndexError, TypeError):
        raise RuntimeError("Resposta inesperada do Gemini")


def build_fallback_message(panel_name: str) -> str:
    return f"Atualização detectada no painel '{panel_name}'. Resumo automático indisponível no momento."


# ===================== WhatsApp Cloud API =====================

def _graph_messages_endpoint() -> str:
    # Ex.: https://graph.facebook.com/v21.0/<PHONE_NUMBER_ID>/messages
    return f"{META_API_BASE}/{META_API_VERSION}/{META_PHONE_NUMBER_ID}/messages"


def send_whatsapp_template(to_e164: str, vars_list: List[str], url_param: Optional[str] = None) -> Dict[str, object]:
    """
    Envia TEMPLATE (obrigatório fora da janela de 24h).
    vars_list = [nome_qvf, top3, resumo, hash_curto, timestamp]
    Ajuste a contagem para bater com seu template aprovado.
    """
    if not (META_PERMANENT_TOKEN and META_PHONE_NUMBER_ID):
        return {"status": "skipped_no_whatsapp_credentials"}

    headers = {"Authorization": f"Bearer {META_PERMANENT_TOKEN}", "Content-Type": "application/json"}

    components = [
        {"type": "body", "parameters": [{"type": "text", "text": v} for v in vars_list]}
    ]
    # Se seu template tiver botão URL com placeholder, habilite este bloco:
    if url_param is not None:
        components.append({
            "type": "button",
            "sub_type": "url",
            "index": "0",
            "parameters": [{"type": "text", "text": url_param}],
        })

    payload = {
        "messaging_product": "whatsapp",
        "to": to_e164,
        "type": "template",
        "template": {"name": WHATSAPP_TEMPLATE_NAME, "language": {"code": WHATSAPP_TEMPLATE_LANG}, "components": components},
    }

    # Retry simples p/ 429/5xx
    last = None
    for attempt in range(3):
        r = requests.post(_graph_messages_endpoint(), headers=headers, json=payload, timeout=REQUEST_TIMEOUT)
        if r.status_code not in (429,) and r.status_code < 500:
            try:
                r.raise_for_status()
                mid = (r.json().get("messages") or [{}])[0].get("id")
                return {"status": "ok", "id": mid, "http": r.status_code}
            except Exception as exc:
                logger.error("Erro WhatsApp template: %s | resp=%s", exc, r.text)
                return {"status": "error", "error": str(exc), "http": r.status_code, "response": r.text}
        time.sleep(2 * (attempt + 1))
        last = r
    return {"status": "error", "http": getattr(last, "status_code", None), "response": getattr(last, "text", None)}


def send_whatsapp_text(to_e164: str, text: str) -> Dict[str, object]:
    """
    Fallback de texto livre (só funciona se o usuário falou nas últimas 24h).
    """
    if not (META_PERMANENT_TOKEN and META_PHONE_NUMBER_ID):
        return {"status": "skipped_no_whatsapp_credentials"}

    headers = {"Authorization": f"Bearer {META_PERMANENT_TOKEN}", "Content-Type": "application/json"}
    payload = {"messaging_product": "whatsapp", "to": to_e164, "type": "text", "text": {"body": text}}

    try:
        r = requests.post(_graph_messages_endpoint(), headers=headers, json=payload, timeout=REQUEST_TIMEOUT)
        r.raise_for_status()
        mid = (r.json().get("messages") or [{}])[0].get("id")
        return {"status": "ok", "id": mid, "http": r.status_code}
    except Exception as exc:
        logger.error("Erro WhatsApp text: %s | resp=%s", exc, getattr(locals().get("r", None), "text", ""))
        return {"status": "error", "error": str(exc), "response": getattr(locals().get("r", None), "text", "")}


# ===================== FastAPI =====================

@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/enviar")
async def enviar(req: Request):
    try:
        payload = await req.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="JSON inválido") from exc

    panel = payload.get("panel", {}) or {}
    diff = payload.get("diff", {}) or {}
    phones = payload.get("authorized_phones") or []
    instructions = payload.get("instrucoes")
    panel_name = panel.get("name") or panel.get("file_name") or "Painel"

    # Monta prompt para Gemini
    prompt = build_prompt(panel, diff, extra=str(instructions) if instructions else None)

    try:
        resumo = call_gemini(prompt)
    except Exception as exc:
        logger.warning("Falha ao gerar texto com Gemini: %s", exc)
        resumo = build_fallback_message(panel_name)

    # Top3 mudanças (bullets curtos)
    changes = summarize_diff(diff)
    top3 = "\n".join([f"• {c}" for c in changes[:3]]) or "• Atualizações internas (manifest)"
    if len(changes) > 3:
        top3 += f"\n(+{len(changes)-3})"

    # Hash curto (se vier no payload)
    hash_hex = str(panel.get("hash") or diff.get("hash") or payload.get("hash") or "")
    hash_curto = (hash_hex[:7] if hash_hex else "—")

    ts_local = time.strftime("%Y-%m-%d %H:%M:%S")

    # Telefones: se não vierem no payload, usa DESTINATION_PHONE do .env
    if not phones and DESTINATION_PHONE:
        phones = [{"phone_e164": DESTINATION_PHONE}]

    deliveries: List[Dict[str, object]] = []
    for record in phones:
        phone_number = record.get("phone_e164")
        if not phone_number:
            continue

        # 1) Tente enviar TEMPLATE (Cloud API compliance)
        vars_list = [panel_name, top3, resumo[:900], hash_curto, ts_local]
        tpl = send_whatsapp_template(phone_number, vars_list)

        if tpl.get("status") == "ok":
            deliveries.append({"to": phone_number, **tpl})
            continue

        # 2) Fallback: texto livre (só funciona na janela de 24h)
        text = (
            f"🚨 Atualização no QVF *{panel_name}*\n\n"
            f"🧩 Mudanças:\n{top3}\n\n"
            f"📝 Resumo:\n{resumo}\n\n"
            f"🔎 Hash: {hash_curto} | ⏱️ {ts_local}"
        )
        txt = send_whatsapp_text(phone_number, text)
        deliveries.append({"to": phone_number, **txt})

    delivered = [d for d in deliveries if d.get("status") == "ok"]
    failed = [d for d in deliveries if d.get("status") == "error"]
    skipped = [d for d in deliveries if str(d.get("status", "")).startswith("skipped")]

    return {
        "status": "ok",
        "delivered": delivered,
        "failed": failed,
        "skipped": skipped,
        "preview_message": resumo,
        "template_used": WHATSAPP_TEMPLATE_NAME,
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8001)
