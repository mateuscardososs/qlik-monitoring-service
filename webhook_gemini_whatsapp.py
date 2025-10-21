from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional

import httpx
from fastapi import Body, Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.settings import load_settings

settings = load_settings()


class MaskSecretsFilter(logging.Filter):
    """Filter that redacts sensitive values from log records."""

    def __init__(self, secrets: List[str]) -> None:
        super().__init__()
        self.secrets = [secret for secret in secrets if secret]

    def _mask(self, value: str) -> str:
        masked = value
        for secret in self.secrets:
            masked = masked.replace(secret, "***")
        return masked

    def filter(self, record: logging.LogRecord) -> bool:  # pragma: no cover - defensive logging
        if not self.secrets:
            return True
        if isinstance(record.msg, str):
            record.msg = self._mask(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(self._mask(arg) if isinstance(arg, str) else arg for arg in record.args)
        for key, value in list(record.__dict__.items()):
            if isinstance(value, str):
                record.__dict__[key] = self._mask(value)
        return True


class JsonFormatter(logging.Formatter):
    """JSON logging formatter."""

    def __init__(self) -> None:
        super().__init__()

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in ("panel_id", "panel_name", "hash_prefix", "status_code", "phone"):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def _to_log_level(name: str) -> int:
    mapping = {
        "CRITICAL": logging.CRITICAL,
        "ERROR": logging.ERROR,
        "WARNING": logging.WARNING,
        "INFO": logging.INFO,
        "DEBUG": logging.DEBUG,
        "TRACE": 5,
    }
    return mapping.get(name.upper(), logging.INFO)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    if settings.log_format == "json":
        formatter = JsonFormatter()
    else:
        formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    handler.setFormatter(formatter)

    secrets = [
        settings.scanner_token,
        settings.meta_permanent_token or "",
        settings.meta_phone_number_id or "",
        settings.gemini_api_key or "",
    ]
    handler.addFilter(MaskSecretsFilter(secrets))

    root = logging.getLogger()
    root.setLevel(_to_log_level(settings.log_level))
    root.handlers.clear()
    root.addHandler(handler)


configure_logging()
logger = logging.getLogger("webhook")


class PanelInfo(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    name: Optional[str] = None
    file_name: str
    hash: str

    @property
    def display_name(self) -> str:
        return self.name or self.file_name


class PhoneInfo(BaseModel):
    model_config = ConfigDict(extra="ignore")

    phone_e164: str
    permission_level: Optional[str] = None


class WebhookPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    panel: PanelInfo
    triggered_at: str
    hash: str
    sha256: str
    previous_snapshot: Dict[str, Any] | None = None
    current_snapshot: Dict[str, Any] | None = None
    diff: Dict[str, Any] = Field(default_factory=dict)
    authorized_phones: List[PhoneInfo] = Field(default_factory=list)
    instrucoes: Optional[str] = None


app = FastAPI(title="Webhook Gemini + WhatsApp (Cloud API)")


def verify_token(authorization: str = Header(default="")) -> None:
    expected = f"Bearer {settings.scanner_token}"
    if authorization != expected:
        raise HTTPException(status_code=401, detail="Invalid token")


def summarize_diff(diff: Dict[str, Any]) -> List[str]:
    lines: List[str] = []
    for entry in diff.get("changed", []) or []:
        name = entry.get("filename")
        before = entry.get("before", {}) or {}
        after = entry.get("after", {}) or {}
        if not name:
            continue
        lines.append(
            f"{name}: size {before.get('file_size')} -> {after.get('file_size')} | CRC {before.get('crc')} -> {after.get('crc')}"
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


def build_prompt(panel: PanelInfo, diff: Dict[str, Any], extra: Optional[str] = None) -> str:
    panel_name = panel.display_name
    change_lines = summarize_diff(diff)
    if not change_lines:
        change_lines = ["Atualizações de artefatos internos do painel (manifest)."]
    formatted = "\n".join(f"- {line}" for line in change_lines)
    prompt = f"""
Você é um assistente de dados. Escreva um resumo executivo, curto (2-4 linhas), sobre as mudanças detectadas no painel "{panel_name}".

Regras:
- Linguagem clara e objetiva.
- Quando houver valores numéricos: "de -> para" + percentual.
- Se forem mudanças de arquivos internos (manifest), descreva quais componentes mudaram (ex.: métricas, script de carga, metadados).

Mudanças:
{formatted}
""".strip()
    if extra:
        prompt += f"\n\nInstruções adicionais:\n{extra}"
    return prompt


def _http_timeout() -> httpx.Timeout:
    return httpx.Timeout(
        timeout=settings.http_timeout,
        connect=settings.http_timeout,
        read=settings.http_timeout,
        write=settings.http_timeout,
    )


def call_gemini(prompt: str) -> str:
    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY não configurada")
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{settings.gemini_model}:generateContent?key={settings.gemini_api_key}"
    )
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.3, "topK": 40, "topP": 0.95, "maxOutputTokens": 256},
    }
    with httpx.Client(timeout=_http_timeout()) as client:
        response = client.post(url, json=body)
        response.raise_for_status()
        data = response.json()
    try:
        return data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except (KeyError, IndexError, TypeError) as exc:  # pragma: no cover - defensive parsing
        raise RuntimeError("Resposta inesperada do Gemini") from exc


def build_fallback_message(panel_name: str) -> str:
    return f"Atualização detectada no painel '{panel_name}'. Resumo automático indisponível no momento."


def _graph_messages_endpoint() -> str:
    return f"{settings.meta_api_base.rstrip('/')}/{settings.meta_api_version}/{settings.meta_phone_number_id}/messages"


def _whatsapp_headers() -> Optional[Dict[str, str]]:
    if not (settings.meta_permanent_token and settings.meta_phone_number_id):
        return None
    return {
        "Authorization": f"Bearer {settings.meta_permanent_token}",
        "Content-Type": "application/json; charset=utf-8",
    }


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.5, min=1, max=8),
    retry=retry_if_exception_type((httpx.RequestError, httpx.HTTPStatusError)),
)
def _post_whatsapp(payload: Dict[str, Any], headers: Dict[str, str]) -> httpx.Response:
    with httpx.Client(timeout=_http_timeout()) as client:
        response = client.post(_graph_messages_endpoint(), headers=headers, json=payload)
        if response.status_code == 429 or response.status_code >= 500:
            raise httpx.HTTPStatusError(
                f"WhatsApp HTTP {response.status_code}",
                request=response.request,
                response=response,
            )
        response.raise_for_status()
        return response


def send_whatsapp_template(to_e164: str, vars_list: List[str]) -> Dict[str, Any]:
    headers = _whatsapp_headers()
    if headers is None:
        return {"status": "skipped_no_whatsapp_credentials"}

    payload = {
        "messaging_product": "whatsapp",
        "to": to_e164,
        "type": "template",
        "template": {
            "name": settings.whatsapp_template_name,
            "language": {"code": settings.whatsapp_template_lang},
            "components": [
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": value} for value in vars_list],
                }
            ],
        },
    }

    try:
        response = _post_whatsapp(payload, headers)
        mid = (response.json().get("messages") or [{}])[0].get("id")
        return {"status": "ok", "id": mid, "http": response.status_code}
    except httpx.HTTPStatusError as exc:
        error_context = {
            "phone": to_e164,
            "status_code": exc.response.status_code,
            "response_text": exc.response.text,
        }
        logger.error("Erro WhatsApp template: %s", exc, extra=error_context)
        return {
            "status": "error",
            "error": str(exc),
            "http": exc.response.status_code,
            "response": exc.response.text,
        }
    except httpx.RequestError as exc:  # pragma: no cover - networking issues
        logger.error("Erro WhatsApp template: %s", exc, extra={"phone": to_e164})
        return {"status": "error", "error": str(exc)}


def send_whatsapp_text(to_e164: str, panel_name: str, resumo: str, top3: str, hash_curto: str, ts_local: str) -> Dict[str, Any]:
    headers = _whatsapp_headers()
    if headers is None:
        return {"status": "skipped_no_whatsapp_credentials"}

    body_text = (
        f"Atualização no QVF *{panel_name}*\n\n"
        f"Mudanças:\n{top3}\n\n"
        f"Resumo:\n{resumo}\n\n"
        f"Hash: {hash_curto} | {ts_local}"
    )

    payload = {
        "messaging_product": "whatsapp",
        "to": to_e164,
        "type": "text",
        "text": {"body": body_text},
    }

    try:
        response = _post_whatsapp(payload, headers)
        mid = (response.json().get("messages") or [{}])[0].get("id")
        return {"status": "ok", "id": mid, "http": response.status_code}
    except httpx.HTTPStatusError as exc:
        error_context = {
            "phone": to_e164,
            "status_code": exc.response.status_code,
            "response_text": exc.response.text,
        }
        logger.error("Erro WhatsApp texto: %s", exc, extra=error_context)
        return {
            "status": "error",
            "error": str(exc),
            "http": exc.response.status_code,
            "response": exc.response.text,
        }
    except httpx.RequestError as exc:  # pragma: no cover
        logger.error("Erro WhatsApp texto: %s", exc, extra={"phone": to_e164})
        return {"status": "error", "error": str(exc)}


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.post("/enviar")
async def enviar(
    payload: WebhookPayload = Body(...),
    _: None = Depends(verify_token),
) -> Dict[str, Any]:
    panel = payload.panel
    panel_name = panel.display_name
    hash_hex = panel.hash or payload.sha256 or payload.hash

    # Contexto de log para todas as operações desta requisição
    log_context = {
        "panel_id": panel.id,
        "panel_name": panel_name,
        "hash_prefix": hash_hex[:7] if hash_hex else "-",
    }

    prompt = build_prompt(panel, payload.diff, extra=payload.instrucoes)
    logger.info("Processando webhook para o painel", extra=log_context)
    try:
        resumo = call_gemini(prompt)
    except Exception as exc:  # pragma: no cover - depende de ambiente externo
        logger.warning("Falha ao gerar texto com Gemini: %s", exc, extra=log_context)
        resumo = build_fallback_message(panel_name)

    changes = summarize_diff(payload.diff)
    top3 = "\n".join(f"- {item}" for item in changes[:3]) or "- Atualizações internas (manifest)"
    if len(changes) > 3:
        top3 += f"\n(+{len(changes) - 3})"

    hash_curto = hash_hex[:7] if hash_hex else "-"
    ts_local = time.strftime("%Y-%m-%d %H:%M:%S")

    phones = payload.authorized_phones
    if not phones and settings.destination_phone:
        phones = [PhoneInfo(phone_e164=settings.destination_phone)]

    deliveries: List[Dict[str, Any]] = []
    for record in phones:
        phone_number = record.phone_e164
        if not phone_number:
            continue

        vars_list = [panel_name, top3, resumo[:900], hash_curto, ts_local]
        template_result = send_whatsapp_template(phone_number, vars_list)
        deliveries.append({"to": phone_number, "type": "template", **template_result})
        if template_result.get("status") == "ok":
            continue

        text_result = send_whatsapp_text(phone_number, panel_name, resumo[:1000], top3, hash_curto, ts_local)
        deliveries.append({"to": phone_number, "type": "text_fallback", **text_result})

    delivered = [d for d in deliveries if d.get("status") == "ok"]
    failed = [d for d in deliveries if d.get("status") == "error"]
    skipped = [d for d in deliveries if str(d.get("status", "")).startswith("skipped")]

    return {
        "status": "ok",
        "delivered": delivered,
        "failed": failed,
        "skipped": skipped,
        "preview_message": resumo,
        "template_used": settings.whatsapp_template_name,
    }
    logger.info("Processamento do webhook concluído", extra=log_context)


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8001)
