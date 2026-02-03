# api/webhook.py
from __future__ import annotations

import json
import logging
import smtplib
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import anyio
import httpx
from fastapi import Body, Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from configs.settings import Settings, get_settings, load_settings
from qlik.notification_service import WebhookNotificationService
from qlik.panel_metrics_config import get_panel_config
from utils.database import Panel, PanelSemanticSnapshot, get_session, init_engine


# ----------------------------- Logging --------------------------------- #
class MaskSecretsFilter(logging.Filter):
    """Aplica mascaramento simples para valores sensíveis."""

    def __init__(self, secrets: List[Optional[str]]) -> None:
        super().__init__()
        self._secrets = [value for value in secrets if value]

    def _mask(self, text: str) -> str:
        masked = text
        for secret in self._secrets:
            masked = masked.replace(secret, "***")
        return masked

    def filter(self, record: logging.LogRecord) -> bool:
        if not self._secrets:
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
    """Formatter JSON com campos padrão para observabilidade."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("panel_id", "panel_name", "hash_prefix", "status_code", "phone", "email"):
            value = getattr(record, key, None)
            if value:
                payload[key] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def _to_log_level(name: str) -> int:
    mapping = {"CRITICAL": 50, "ERROR": 40, "WARNING": 30, "INFO": 20, "DEBUG": 10, "TRACE": 5}
    return mapping.get(name.upper(), logging.INFO)


def configure_logging(settings: Settings) -> None:
    """Aplica configuração de logging baseada no .env."""
    handler = logging.StreamHandler()
    formatter = JsonFormatter() if settings.log_format == "json" else logging.Formatter(
        "%(asctime)s %(levelname)-8s %(name)-15s %(message)s [%(panel_id)s %(panel_name)s %(hash_prefix)s]"
    )
    handler.setFormatter(formatter)

    secrets = [
        settings.scanner_token,
        settings.gemini_api_key,
        settings.meta_permanent_token,
        settings.meta_phone_number_id,
        settings.smtp_password,
    ]
    handler.addFilter(MaskSecretsFilter(secrets))

    root = logging.getLogger()
    root.setLevel(_to_log_level(settings.log_level))
    for current in root.handlers[:]:
        root.removeHandler(current)
    root.addHandler(handler)

    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


# ----------------------------- App ------------------------------------- #
app = FastAPI(title="Webhook Gemini WhatsApp")
logger = logging.getLogger("webhook")


def _has_whatsapp_credentials(settings: Settings) -> bool:
    token = (settings.meta_permanent_token or "").strip()
    phone_id = (settings.meta_phone_number_id or "").strip()
    return phone_id.isdigit() and len(token) > 50


@app.on_event("startup")
async def _startup() -> None:
    load_settings.cache_clear()
    settings = load_settings()
    configure_logging(settings)
    if not _has_whatsapp_credentials(settings):
        logger.info(
            "Pulando WhatsApp (sem credenciais validas)",
            extra={"panel_id": "-", "panel_name": "-", "hash_prefix": "-"},
        )
    logger.info("Webhook inicializado", extra={"panel_id": "-", "panel_name": "-", "hash_prefix": "-"})


# ----------------------------- Schemas --------------------------------- #
class PanelInfo(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: int
    name: Optional[str] = None
    file_name: str
    hash: str

    @property
    def display_name(self) -> str:
        return self.name or self.file_name


class ContactInfo(BaseModel):
    model_config = ConfigDict(extra="ignore")
    phone_e164: Optional[str] = None
    email: Optional[str] = None
    permission_level: Optional[str] = None


class WebhookPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")
    panel: PanelInfo
    triggered_at: str
    hash: str
    sha256: str
    previous_snapshot: Optional[Dict[str, Any]] = None
    current_snapshot: Optional[Dict[str, Any]] = None
    diff: Dict[str, Any] = Field(default_factory=dict)
    semantic_snapshot: Optional[Dict[str, Any]] = None
    semantic_diff: List[str] = Field(default_factory=list)
    authorized_contacts: List[ContactInfo] = Field(default_factory=list)
    instrucoes: Optional[str] = None


# ----------------------------- Segurança -------------------------------- #
async def verify_token(
    authorization: str = Header(default=""),
    settings: Settings = Depends(get_settings),
) -> None:
    expected = f"Bearer {settings.scanner_token}"
    if authorization != expected:
        logger.warning("Token invalido recebido", extra={"panel_id": "-", "panel_name": "-", "hash_prefix": "-"})
        raise HTTPException(status_code=401, detail="Invalid token")


# ----------------------------- Gemini ---------------------------------- #
def summarize_diff(diff: Dict[str, Any]) -> List[str]:
    lines: List[str] = []
    for entry in diff.get("changed", []) or []:
        name = entry.get("filename")
        before = entry.get("before", {}) or {}
        after = entry.get("after", {}) or {}
        if name:
            lines.append(
                f"{name}: size {before.get('file_size')}->{after.get('file_size')} | CRC {before.get('crc')}->{after.get('crc')}"
            )
    for entry in diff.get("added", []) or []:
        if entry and entry.get("filename"):
            lines.append(f"{entry['filename']}: novo artefato interno")
    for entry in diff.get("removed", []) or []:
        if entry and entry.get("filename"):
            lines.append(f"{entry['filename']}: removido do pacote")
    return lines


def build_prompt_from_insights(
    panel: PanelInfo,
    semantic_lines: list[str] | None,
    extra: str | None = None,
) -> str:
    insights = [s.strip() for s in (semantic_lines or []) if s and str(s).strip()]
    if not insights:
        insights = ["Nenhum insight semântico foi informado no webhook nesta atualização."]

    formatted = "\n".join(f"- {line}" for line in insights[:20])

    prompt = (
        "Você é um assistente de comunicação executiva.\n"
        f'Gere um resumo curto e claro (máx. 6 linhas) sobre o painel "{panel.display_name}".\n\n'
        f"INSIGHTS recebidos:\n{formatted}\n\n"
        "Regras:\n"
        "- Escreva para público não técnico.\n"
        "- Evite termos como CRC, hash, manifest, engine, expressão.\n"
        "- Foque em impacto e significado do que mudou.\n"
        "- Se houver números/percentuais nos insights, mencione-os.\n"
    )
    if extra:
        prompt += f"\nInstruções adicionais:\n{extra}"
    return prompt


def _http_timeout(settings: Settings) -> httpx.Timeout:
    return httpx.Timeout(settings.http_timeout)


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type((httpx.RequestError, httpx.HTTPStatusError)),
)
async def call_gemini(prompt: str, context: dict, settings: Settings) -> str | None:
    """
    Chama o Gemini e devolve o texto gerado.
    - Usa context como dict (panel_id, panel_name, hash_prefix)
    - Aceita finishReason=MAX_TOKENS como sucesso parcial
    """
    logger_local = logging.getLogger("webhook")

    log_extra = {
        "panel_id": context.get("panel_id", "-"),
        "panel_name": context.get("panel_name", "-"),
        "hash_prefix": context.get("hash_prefix", "-"),
    }

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent"

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.3,
            "topK": 40,
            "topP": 0.95,
            "maxOutputTokens": 1024,
        },
    }

    try:
        async with httpx.AsyncClient(timeout=_http_timeout(settings)) as client:
            response = await client.post(
                url,
                params={"key": settings.gemini_api_key},
                json=payload,
            )
            response.raise_for_status()
            data = response.json()

        candidate = (data.get("candidates") or [{}])[0]
        finish_reason = candidate.get("finishReason", "UNKNOWN")

        content = candidate.get("content") or {}
        parts = content.get("parts") or []
        text = "".join(p.get("text", "") for p in parts).strip()

        if not text:
            logger_local.warning(
                "Gemini retornou vazio (finishReason=%s)",
                finish_reason,
                extra=log_extra,
            )
            return None

        if finish_reason not in ("STOP", "MAX_TOKENS"):
            logger_local.warning(
                "Gemini finalizou com motivo inesperado: %s (usando texto mesmo assim)",
                finish_reason,
                extra=log_extra,
            )

        logger_local.info(
            "Gemini respondeu com %d caracteres (finishReason=%s)",
            len(text),
            finish_reason,
            extra=log_extra,
        )
        return text

    except Exception as e:
        logger_local.warning("Gemini falhou: %s", str(e), extra=log_extra)
        return None


# ----------------------------- DB Helpers ------------------------------ #
_db_ready = False


def _get_db_session(settings: Settings):
    """Inicializa o engine sob demanda e devolve uma sessão ou None se falhar."""
    global _db_ready
    try:
        if not _db_ready:
            init_engine(settings.database_url)
            _db_ready = True
        return get_session()
    except Exception:
        return None


def _load_config_objects(panel_id: int, settings: Settings) -> list[dict[str, Any]]:
    """Busca objetos cadastrados para o painel (panel_objects)."""
    session = _get_db_session(settings)
    if session is None:
        return []
    try:
        cfg = get_panel_config(session, panel_id)
        return cfg.get("objects") or []
    except Exception:
        return []
    finally:
        session.close()


def _load_filter_config(panel_id: int, settings: Settings) -> Dict[str, Any]:
    """Busca filter_config do painel (JSON) para decidir cenários/filtros de email."""
    session = _get_db_session(settings)
    if session is None:
        return {}
    try:
        panel = session.query(Panel).filter(Panel.id == panel_id).one_or_none()
        if panel and isinstance(panel.filter_config, dict):
            return panel.filter_config
    except Exception:
        return {}
    finally:
        session.close()
    return {}


def _load_semantic_snapshot_from_db(panel_id: int, settings: Settings) -> Dict[str, Any] | None:
    session = _get_db_session(settings)
    if session is None:
        return None
    try:
        row = (
            session.query(PanelSemanticSnapshot)
            .filter(PanelSemanticSnapshot.panel_id == panel_id)
            .one_or_none()
        )
        return row.data if row else None
    except Exception:
        return None
    finally:
        session.close()


# ----------------------------- Helpers de email ----------------------- #
def _extract_object_rows(payload: WebhookPayload, settings: Settings) -> list[dict[str, str]]:
    """
    Extrai linhas de objetos/KPIs do painel:
    Prioridade:
      1) payload.semantic_snapshot
      2) panel_semantic_snapshots (DB)
      3) payload.current_snapshot.manifest
    """
    rows: list[dict[str, str]] = []

    # 1) Semantic snapshot (payload ou banco)
    semantic_raw = payload.semantic_snapshot or _load_semantic_snapshot_from_db(payload.panel.id, settings) or {}

    # Aceita formatos:
    #   {"objects": {...}}
    #   {"baseline": {...}, "scenarios": {...}}
    #   {"scenarios": {...}}
    #   {...} (mapeamento direto id->info)
    filter_cfg = _load_filter_config(payload.panel.id, settings) or {}
    prefer_filtered = bool(
        filter_cfg.get("email_use_scenario")
        or filter_cfg.get("email_use_filters")
        or filter_cfg.get("email_use_filtered")
        or (isinstance(filter_cfg.get("scenarios"), list) and filter_cfg.get("scenarios"))
    )
    desired_scenario = str(
        filter_cfg.get("email_scenario")
        or filter_cfg.get("email_scenario_name")
        or ""
    ).strip()

    scenario_maps: list[tuple[Optional[str], dict[str, Any]]] = []
    scenario_seen: set[str] = set()
    if isinstance(semantic_raw, dict):
        scenarios = semantic_raw.get("scenarios") if isinstance(semantic_raw.get("scenarios"), dict) else None
        baseline = semantic_raw.get("baseline") if isinstance(semantic_raw.get("baseline"), dict) else None
        objects_direct = semantic_raw.get("objects") if isinstance(semantic_raw.get("objects"), dict) else None

        if prefer_filtered and scenarios:
            # primeiro o cenário desejado (se houver), depois os demais, sem duplicar
            ordered = []
            if desired_scenario and desired_scenario in scenarios and isinstance(scenarios[desired_scenario], dict):
                ordered.append((desired_scenario, scenarios[desired_scenario]))
            for name, sc_obj in scenarios.items():
                if name == desired_scenario:
                    continue
                if isinstance(sc_obj, dict):
                    ordered.append((name, sc_obj))
            for name, sc_obj in ordered:
                if name in scenario_seen:
                    continue
                scenario_seen.add(name)
                scenario_maps.append((name, sc_obj))
        elif objects_direct:
            scenario_maps.append((None, objects_direct))
        elif baseline:
            scenario_maps.append((None, baseline))
        elif scenarios:
            for name, sc_obj in scenarios.items():
                if isinstance(sc_obj, dict):
                    if name in scenario_seen:
                        continue
                    scenario_seen.add(name)
                    scenario_maps.append((name, sc_obj))
        else:
            scenario_maps.append((None, semantic_raw if isinstance(semantic_raw, dict) else {}))
    else:
        scenario_maps.append((None, {}))

    # 2) Manifest (fallback)
    manifest = (payload.current_snapshot or {}).get("manifest") or []
    manifest_by_id: dict[str, dict[str, Any]] = {}
    if isinstance(manifest, list):
        for m in manifest:
            if isinstance(m, dict) and m.get("id"):
                manifest_by_id[str(m["id"]).strip()] = m

    def _norm(x: Any) -> str:
        return str(x or "").strip()

    def _value_text(raw: Any) -> str:
        """
        Converte valores do snapshot para texto.
        Aceita:
          - {"qText": "..."} / {"qNum": 123}
          - {"value": {"qText":...}} / {"value": "..."}
          - números/strings
        """
        if raw is None:
            return "Sem leitura"

        if isinstance(raw, dict):
            # se vier embrulhado
            if "value" in raw:
                raw = raw.get("value")

            if isinstance(raw, dict):
                # padrões Qlik
                if raw.get("qText") not in (None, ""):
                    return str(raw.get("qText"))
                if raw.get("qNum") not in (None, ""):
                    return str(raw.get("qNum"))
                # genérico
                if raw.get("text") not in (None, ""):
                    return str(raw.get("text"))
                if raw.get("label") not in (None, ""):
                    return str(raw.get("label"))
                if raw.get("result") not in (None, ""):
                    return str(raw.get("result"))
                if raw.get("value") not in (None, ""):
                    return str(raw.get("value"))

            # se for dict estranho, tenta serializar curto
            try:
                s = json.dumps(raw, ensure_ascii=False)
                return s if len(s) <= 120 else "Sem leitura"
            except Exception:
                return "Sem leitura"

        # primitives
        txt = str(raw).strip()
        return txt if txt else "Sem leitura"

    def _get_semantic_info(sem_map: dict[str, Any], obj_id: str, name: str) -> dict[str, Any] | None:
        """Tenta achar no semantic por id e por name (normalizado)."""
        oid = _norm(obj_id)
        nm = _norm(name)

        # por id direto
        if oid and oid in sem_map and isinstance(sem_map.get(oid), dict):
            return sem_map[oid]

        # por name direto
        if nm and nm in sem_map and isinstance(sem_map.get(nm), dict):
            return sem_map[nm]

        # tenta variações: lower
        if oid and oid.lower() in sem_map and isinstance(sem_map.get(oid.lower()), dict):
            return sem_map[oid.lower()]
        if nm and nm.lower() in sem_map and isinstance(sem_map.get(nm.lower()), dict):
            return sem_map[nm.lower()]

        return None

    # Prioriza o cadastro do banco (panel_objects)
    config_objects = _load_config_objects(payload.panel.id, settings) or []

    def _append_rows_from_semantic(sem_map: dict[str, Any], scenario_label: Optional[str]) -> None:
        if not config_objects:
            return
        seen: set[str] = set()
        for obj in config_objects:
            obj_id = _norm(obj.get("object_id") or obj.get("id"))
            name = _norm(obj.get("name") or obj_id or "-")

            info = _get_semantic_info(sem_map, obj_id, name) or {}

            # tenta fallback no manifest
            manifest_entry = manifest_by_id.get(obj_id) or manifest_by_id.get(name)

            expr_text = "Sem leitura"
            raw_value: Any = None

            if isinstance(info, dict) and info:
                expr_text = _norm(info.get("expression") or info.get("definition") or info.get("expr")) or "Sem leitura"
                raw_value = info.get("value") if "value" in info else info.get("layout") or info.get("result")

            if (not raw_value or _value_text(raw_value) == "Sem leitura") and manifest_entry:
                if expr_text == "Sem leitura":
                    expr_text = _norm(manifest_entry.get("definition")) or "Sem leitura"
                raw_value = manifest_entry.get("value")

            value_text = _value_text(raw_value)
            title = name if not scenario_label else f"{name} ({scenario_label})"

            rows.append(
                {
                    "id": obj_id or name,
                    "title": title,
                    "expression": expr_text,
                    "value": value_text,
                }
            )
            # marca tanto o id quanto o nome para evitar duplicar na varredura de extras
            if obj_id:
                seen.add(obj_id)
            if name:
                seen.add(name)

        # adiciona entradas semânticas extras que não estavam no config (se vierem com title)
        for k, v in (sem_map or {}).items():
            kk = _norm(k)
            if not kk or kk in seen:
                continue
            if not isinstance(v, dict):
                continue
            title_base = _norm(v.get("title") or v.get("name") or kk)
            title = title_base if not scenario_label else f"{title_base} ({scenario_label})"
            value_text = _value_text(v.get("value") or v.get("result"))
            expr_text = _norm(v.get("expression") or v.get("definition") or v.get("expr")) or "Sem leitura"
            rows.append({"id": kk, "title": title, "expression": expr_text, "value": value_text})
            # evita duplicar se houver mais de uma key representando o mesmo indicador
            seen.add(kk)

    for label, sem_map in scenario_maps:
        if isinstance(sem_map, dict) and sem_map:
            _append_rows_from_semantic(sem_map, label)

    if rows:
        return rows

    # Fallback final: usa manifest puro
    if isinstance(manifest, list):
        for entry in manifest:
            if not isinstance(entry, dict):
                continue
            obj_id = _norm(entry.get("id"))
            if not obj_id:
                continue
            rows.append(
                {
                    "id": obj_id,
                    "title": _norm(entry.get("title") or obj_id),
                    "expression": _norm(entry.get("definition")) or "Sem leitura",
                    "value": _value_text(entry.get("value")),
                }
            )

    return rows


def _render_objects_table_simple(rows: list[dict[str, str]]) -> str:
    """Gera HTML de tabela simples com Indicador e Valor (formato executivo)."""
    header = """
    <table style="border-collapse:collapse; width:100%; margin-top:12px; font-family:Arial, Helvetica, sans-serif; font-size:14px;">
      <thead>
        <tr style="background:#f7f7f7; border:1px solid #ddd;">
          <th style="padding:8px 10px; border:1px solid #ddd; text-align:left;">Indicador</th>
          <th style="padding:8px 10px; border:1px solid #ddd; text-align:right;">Valor</th>
        </tr>
      </thead>
      <tbody>
    """
    body_rows = []
    for r in rows:
        title = (r.get("title") or "-").replace("<", "&lt;").replace(">", "&gt;")
        value = (r.get("value") or "Sem leitura").replace("<", "&lt;").replace(">", "&gt;")
        body_rows.append(
            f"""
        <tr>
          <td style="padding:8px 10px; border:1px solid #ddd;">{title}</td>
          <td style="padding:8px 10px; border:1px solid #ddd; text-align:right;"><strong>{value}</strong></td>
        </tr>
        """
        )
    footer = "\n      </tbody>\n    </table>"
    return header + "".join(body_rows) + footer


# ----------------------------- WhatsApp -------------------------------- #
def _whatsapp_headers(settings: Settings) -> Optional[Dict[str, str]]:
    token = (settings.meta_permanent_token or "").strip()
    phone_id = (settings.meta_phone_number_id or "").strip()
    if not token or not phone_id:
        return None
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=utf-8",
    }


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.5, min=1, max=8),
    retry=retry_if_exception_type((httpx.RequestError, httpx.HTTPStatusError)),
)
async def _post_whatsapp(
    payload: Dict[str, Any],
    headers: Dict[str, str],
    context: Dict[str, Any],
    settings: Settings,
) -> httpx.Response:
    endpoint = f"{settings.meta_api_base.rstrip('/')}/{settings.meta_api_version}/{settings.meta_phone_number_id}/messages"
    async with httpx.AsyncClient(timeout=_http_timeout(settings)) as client:
        response = await client.post(endpoint, headers=headers, json=payload)
        if response.status_code in {429, 500, 502, 503, 504}:
            raise httpx.HTTPStatusError(
                f"WhatsApp HTTP {response.status_code}", request=response.request, response=response
            )
        response.raise_for_status()
        return response


async def send_whatsapp_template(
    to_e164: str,
    vars_list: List[str],
    context: Dict[str, Any],
    settings: Settings,
) -> Dict[str, Any]:
    headers = _whatsapp_headers(settings)
    log_context = {**context, "phone": to_e164}
    if headers is None:
        logger.info("Pulando WhatsApp (sem credenciais validas)", extra=log_context)
        return {"status": "skipped_missing_whatsapp_credentials"}

    payload = {
        "messaging_product": "whatsapp",
        "to": to_e164,
        "type": "template",
        "template": {
            "name": settings.whatsapp_template_name,
            "language": {"code": settings.whatsapp_template_lang},
            "components": [
                {"type": "body", "parameters": [{"type": "text", "text": value} for value in vars_list]}
            ],
        },
    }

    try:
        logger.info("Enviando template WhatsApp", extra=log_context)
        response = await _post_whatsapp(payload, headers, log_context, settings)
        body = response.json()
        message_id = None
        if isinstance(body.get("messages"), list) and body["messages"]:
            message_id = body["messages"][0].get("id")
        logger.info("Template WhatsApp enviado", extra=log_context)
        return {"status": "ok", "id": message_id, "http": response.status_code}
    except httpx.HTTPStatusError as exc:
        logger.error("Erro HTTP ao enviar template WhatsApp: %s", exc.response.text[:256], extra=log_context)
        return {"status": "error", "error": str(exc), "http": exc.response.status_code, "response": exc.response.text}
    except httpx.RequestError as exc:
        logger.error("Erro de rede WhatsApp template: %s", str(exc), extra=log_context)
        return {"status": "error", "error": str(exc)}
    except Exception as exc:  # pragma: no cover
        logger.exception("Erro inesperado template WhatsApp", extra=log_context)
        return {"status": "error", "error": "unexpected", "details": str(exc)}


async def send_whatsapp_text(
    to_e164: str,
    panel_name: str,
    resumo: str,
    top3: str,
    hash_curto: str,
    ts_local: str,
    context: Dict[str, Any],
    settings: Settings,
) -> Dict[str, Any]:
    headers = _whatsapp_headers(settings)
    log_context = {**context, "phone": to_e164}
    if headers is None:
        logger.info("Pulando WhatsApp (sem credenciais validas)", extra=log_context)
        return {"status": "skipped_missing_whatsapp_credentials"}

    body_text = f"Update: *{panel_name}*\n\nMudancas:\n{top3}\n\nResumo:\n{resumo}\n\nHash:{hash_curto} | {ts_local}"
    if len(body_text) > 4096:
        body_text = f"{body_text[:4090]}..."

    payload = {"messaging_product": "whatsapp", "to": to_e164, "type": "text", "text": {"body": body_text}}

    try:
        logger.info("Enviando texto WhatsApp", extra=log_context)
        response = await _post_whatsapp(payload, headers, log_context, settings)
        data = response.json()
        message_id = None
        if isinstance(data.get("messages"), list) and data["messages"]:
            message_id = data["messages"][0].get("id")
        logger.info("Texto WhatsApp enviado", extra=log_context)
        return {"status": "ok", "id": message_id, "http": response.status_code}
    except httpx.HTTPStatusError as exc:
        logger.error("Erro HTTP ao enviar texto WhatsApp: %s", exc.response.text[:256], extra=log_context)
        return {"status": "error", "error": str(exc), "http": exc.response.status_code, "response": exc.response.text}
    except httpx.RequestError as exc:
        logger.error("Erro de rede WhatsApp texto: %s", str(exc), extra=log_context)
        return {"status": "error", "error": str(exc)}
    except Exception as exc:  # pragma: no cover
        logger.exception("Erro inesperado WhatsApp texto", extra=log_context)
        return {"status": "error", "error": "unexpected", "details": str(exc)}


# ----------------------------- Email ----------------------------------- #
async def send_email_notification(
    to_email: str,
    subject: str,
    body_html: str,
    context: Dict[str, Any],
    settings: Settings,
) -> Dict[str, Any]:
    log_context = {**context, "email": to_email}
    if not all([settings.smtp_host, settings.smtp_username, settings.smtp_password, settings.email_from_address]):
        logger.warning("Configuracao SMTP incompleta, email ignorado", extra=log_context)
        return {"status": "skipped_smtp_config"}

    def _send_email_sync(
        to_email: str,
        subject: str,
        body_html: str,
        context: Dict[str, Any],
        settings: Settings,
    ) -> Dict[str, Any]:
        import ssl
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText

        logger_local = logging.getLogger("webhook")
        log_ctx = {**context, "email": to_email}

        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = settings.email_from_address
        msg["To"] = to_email
        msg.attach(MIMEText(body_html, "html", "utf-8"))

        ctx = ssl.create_default_context()

        try:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as server:
                logger_local.info("Conectando SMTP", extra=log_ctx)
                server.ehlo()
                if settings.smtp_use_tls:
                    server.starttls(context=ctx)
                    server.ehlo()
                logger_local.info("Autenticando SMTP", extra={**log_ctx, "email_login": settings.smtp_username})
                server.login(settings.smtp_username, settings.smtp_password)
                logger_local.info("Enviando email", extra=log_ctx)
                server.sendmail(settings.email_from_address, [to_email], msg.as_string())
                logger_local.info("Email enviado", extra=log_ctx)
            return {"status": "ok"}
        except smtplib.SMTPAuthenticationError as exc:
            logger_local.error(
                "Falha de autenticacao SMTP: %s. Dica: use Senha de App do Outlook/Hotmail e mantenha From igual ao Username.",
                str(exc),
                extra={**log_ctx, "email_login": settings.smtp_username},
            )
            return {"status": "error", "error": "smtp_auth", "details": str(exc)}
        except smtplib.SMTPException as exc:
            logger_local.error("Erro SMTP: %s", str(exc), extra=log_ctx, exc_info=True)
            return {"status": "error", "error": "smtp_error", "details": str(exc)}
        except Exception as exc:  # pragma: no cover
            logger_local.error("Erro inesperado no envio SMTP: %s", str(exc), extra=log_ctx, exc_info=True)
            return {"status": "error", "error": "unexpected", "details": str(exc)}

    return await anyio.to_thread.run_sync(_send_email_sync, to_email, subject, body_html, log_context, settings)


# ----------------------------- Endpoints -------------------------------- #
@app.get("/health", include_in_schema=False)
async def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.post("/test-notification", include_in_schema=False)
async def test_notification(settings: Settings = Depends(get_settings)) -> Dict[str, str]:
    service = WebhookNotificationService(settings)
    service.send_test("Mensagem de teste do sistema")
    return {"status": "sent"}


@app.post("/enviar", summary="Recebe notificacao e dispara mensagens")
async def enviar(
    payload: WebhookPayload = Body(...),
    _: None = Depends(verify_token),
    settings: Settings = Depends(get_settings),
) -> Dict[str, Any]:
    panel = payload.panel
    panel_name = panel.display_name
    hash_hex = panel.hash or payload.sha256 or ""
    context = {"panel_id": panel.id, "panel_name": panel_name, "hash_prefix": (hash_hex[:7] or "-")}
    logger.info("Processando notificacao", extra=context)

    prompt = build_prompt_from_insights(panel, payload.semantic_diff, payload.instrucoes)
    resumo = await call_gemini(prompt, context, settings)
    if not resumo:
        resumo = f"Alteracoes recentes registradas para {panel_name}. Consulte o diff detalhado."

    changes = summarize_diff(payload.diff)
    if payload.semantic_diff:
        changes = payload.semantic_diff + changes
    top_lines = "\n".join(f"- {item}" for item in changes[:3]) or "- Sem detalhes adicionais"
    if len(changes) > 3:
        top_lines += f"\n(+{len(changes) - 3} itens adicionais)"

    hash_curto = hash_hex[:7] if hash_hex else "-"
    ts_local = datetime.now().strftime("%Y-%m-%d %H:%M")

    wa_ok = _has_whatsapp_credentials(settings)
    if not wa_ok:
        logger.info("Pulando WhatsApp (sem credenciais validas)", extra=context)

    contacts = payload.authorized_contacts or []
    if not contacts and settings.destination_phone:
        contacts = [ContactInfo(phone_e164=settings.destination_phone)]

    deliveries: List[Dict[str, Any]] = []
    for contact in contacts:
        results: Dict[str, Any] = {}

        # WhatsApp
        if contact.phone_e164 and wa_ok:
            template_vars = [panel_name, top_lines, resumo[:900], hash_curto, ts_local]
            template_result = await send_whatsapp_template(contact.phone_e164, template_vars, context, settings)
            results["whatsapp_template"] = template_result
            if template_result.get("status") != "ok":
                text_result = await send_whatsapp_text(
                    contact.phone_e164, panel_name, resumo[:1000], top_lines, hash_curto, ts_local, context, settings
                )
                results["whatsapp_text_fallback"] = text_result
        elif contact.phone_e164 and not wa_ok:
            results["whatsapp_template"] = {"status": "skipped_missing_whatsapp_credentials"}

        # Email
        if contact.email:
            subject = f"Update: {panel_name}"

            object_rows = _extract_object_rows(payload, settings)
            objects_table = _render_objects_table_simple(object_rows) if object_rows else ""
            objects_section = f"<h2>Indicadores do painel</h2>{objects_table}" if objects_table else ""

            body_html = (
                "<html><body>"
                f"<p>Segue uma atualização do painel <strong>{panel_name}</strong>.</p>"
                f"<h2>Resumo</h2><p>{resumo.replace(chr(10), '<br>')}</p>"
                f"{objects_section}"
                f"<h2>O que mudou (insights recebidos)</h2><pre>{top_lines}</pre>"
                f"<hr><p><small>Referência: {hash_curto} | {ts_local}</small></p>"
                "</body></html>"
            )
            results["email"] = await send_email_notification(contact.email, subject, body_html, context, settings)

        if results:
            deliveries.append({"contact_info": {"phone": contact.phone_e164, "email": contact.email}, "results": results})

    logger.info("Processamento concluido", extra=context)
    return {
        "status": "completed",
        "panel_info": panel.model_dump(),
        "summary_generated": resumo,
        "deliveries": deliveries,
    }


if __name__ == "__main__":  # pragma: no cover
    import uvicorn
    uvicorn.run("api.webhook:app", host="127.0.0.1", port=8001, reload=False)
