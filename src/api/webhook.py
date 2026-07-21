from __future__ import annotations

import json
import hashlib
import logging
import smtplib
import unicodedata
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import anyio
import httpx
from fastapi import Body, Depends, FastAPI, Header, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from api.admin import bootstrap_admin, router as admin_router
from configs.settings import Settings, get_settings, load_settings
from qlik.notification_service import WebhookNotificationService
from qlik.panel_metrics_config import get_panel_config
from utils.database import Contact, NotificationDelivery, Panel, PanelSemanticSnapshot, get_session, init_engine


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
        settings.database_url,
        settings.scanner_token,
        settings.gemini_api_key,
        settings.meta_permanent_token,
        settings.meta_phone_number_id,
        settings.smtp_password,
        settings.admin_password,
        settings.admin_secret_key,
        settings.qlik_xrfkey,
    ]
    handler.addFilter(MaskSecretsFilter(secrets))

    root = logging.getLogger()
    root.setLevel(_to_log_level(settings.log_level))
    for current in root.handlers[:]:
        root.removeHandler(current)
    root.addHandler(handler)

    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


logger = logging.getLogger("webhook")


def _has_whatsapp_credentials(settings: Settings) -> bool:
    token = (settings.meta_permanent_token or "").strip()
    phone_id = (settings.meta_phone_number_id or "").strip()
    return phone_id.isdigit() and len(token) > 50


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    load_settings.cache_clear()
    settings = load_settings()
    configure_logging(settings)
    bootstrap_admin(settings)
    if not _has_whatsapp_credentials(settings):
        logger.info(
            "Pulando WhatsApp (sem credenciais validas)",
            extra={"panel_id": "-", "panel_name": "-", "hash_prefix": "-"},
        )
    logger.info("Webhook inicializado", extra={"panel_id": "-", "panel_name": "-", "hash_prefix": "-"})
    yield


# ----------------------------- App ------------------------------------- #
app = FastAPI(title="Webhook Gemini WhatsApp", lifespan=_lifespan)
app.include_router(admin_router)
_ADMIN_STATIC_DIR = Path(__file__).resolve().parent / "admin_static"
if _ADMIN_STATIC_DIR.exists():
    app.mount("/admin/static", StaticFiles(directory=str(_ADMIN_STATIC_DIR)), name="admin-static")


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
    contact_id: Optional[int] = None
    phone_e164: Optional[str] = None
    email: Optional[str] = None
    preferred_channel: Optional[str] = None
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
    notification_channel: Optional[str] = None
    rule_object_id: Optional[str] = None
    instrucoes: Optional[str] = None
    trigger_type: Optional[str] = None
    notification_rule_id: Optional[int] = None
    reference_period: Optional[str] = None
    bypass_dedup: bool = False
    manual_force: bool = False
    filter_config: Optional[Dict[str, Any]] = None
    resolved_filter_config: Optional[Dict[str, Any]] = None
    applied_selections: List[Dict[str, Any]] = Field(default_factory=list)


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
        f'Gere um resumo curto e claro sobre o painel "{panel.display_name}".\n\n'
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


_NON_PUBLIC_CONTENT_MARKERS = (
    "disparo manual",
    "mensagem de teste",
    "teste manual",
    "nenhum insight",
    "sem detalhes adicionais",
    "alteracoes recentes registradas",
    "consulte o diff",
    "baseline",
    "mudou de objeto para objeto",
    "fallback",
    "gemini",
    "stack trace",
    "traceback",
    "exception",
    "erro tecnico",
    "manifest",
    "crc",
)


def _normalize_public_text(value: Any) -> str:
    normalized = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(char for char in normalized if not unicodedata.combining(char)).casefold().strip()


def _is_public_content(value: Any) -> bool:
    normalized = _normalize_public_text(value)
    return bool(normalized) and not any(marker in normalized for marker in _NON_PUBLIC_CONTENT_MARKERS)


def _public_insights(changes: List[str]) -> List[str]:
    result: List[str] = []
    seen: set[str] = set()
    for change in changes:
        text = str(change or "").strip()
        normalized = _normalize_public_text(text)
        if not _is_public_content(text) or normalized in seen:
            continue
        seen.add(normalized)
        result.append(text)
    return result


def _is_manual_notification(payload: WebhookPayload) -> bool:
    if _normalize_public_text(payload.trigger_type) == "manual":
        return True
    if _normalize_public_text(payload.hash).startswith("manual-"):
        return True
    return any("disparo manual" in _normalize_public_text(item) for item in payload.semantic_diff)


def _reference_label(payload: WebhookPayload) -> str:
    trigger_type = _normalize_public_text(payload.trigger_type)
    if _is_manual_notification(payload):
        return "envio manual"
    if trigger_type == "test":
        return "envio de teste"
    return "envio automático"


def _professional_summary(panel_name: str) -> str:
    return (
        f"Este relatório apresenta os indicadores atualizados do painel {panel_name}, "
        "conforme os filtros configurados para o período atual."
    )


def _local_timestamp(settings: Settings) -> str:
    try:
        return datetime.now(ZoneInfo(settings.tz)).strftime("%Y-%m-%d %H:%M")
    except ZoneInfoNotFoundError:
        logger.warning("Timezone invalido; usando UTC", extra={"panel_id": "-", "panel_name": "-", "hash_prefix": "-"})
        return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")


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


def _resolve_contact_id(contact: ContactInfo, settings: Settings) -> int | None:
    if contact.contact_id:
        return contact.contact_id
    session = _get_db_session(settings)
    if session is None:
        return None
    try:
        query = session.query(Contact)
        filters = []
        if contact.phone_e164:
            filters.append(Contact.phone_e164 == contact.phone_e164)
        if contact.email:
            filters.append(Contact.email == contact.email)
        if not filters:
            return None
        row = query.filter(*filters[:1]).one_or_none() if len(filters) == 1 else query.filter(filters[0] | filters[1]).one_or_none()
        return row.id if row else None
    except Exception:
        return None
    finally:
        session.close()


def _delivery_status(result: Dict[str, Any]) -> str:
    status_value = str(result.get("status") or "").lower()
    if status_value == "ok":
        return "sent"
    if status_value.startswith("skipped"):
        return "error"
    return "error"


def _delivery_error(result: Dict[str, Any]) -> str | None:
    error = result.get("user_message") or result.get("error") or result.get("details")
    if not error and str(result.get("status") or "").startswith("skipped"):
        error = "Canal não configurado corretamente."
    return str(error)[:4000] if error else None


def _record_delivery(
    *,
    panel_id: int,
    panel_object_id: int | None = None,
    contact: ContactInfo,
    channel: str,
    result: Dict[str, Any],
    summary: str,
    message: str,
    settings: Settings,
    delivery_id: int | None = None,
    rule_panel_id: int | None = None,
    reference_period: str | None = None,
    trigger_type: str | None = None,
    original_filter_config: Dict[str, Any] | None = None,
    resolved_filter_config: Dict[str, Any] | None = None,
    applied_selections: List[Dict[str, Any]] | None = None,
    dedup_reason: str | None = None,
) -> None:
    session = _get_db_session(settings)
    if session is None:
        return
    try:
        delivery = session.get(NotificationDelivery, delivery_id) if delivery_id else None
        if delivery is None:
            delivery = NotificationDelivery(
                panel_id=panel_id if panel_id > 0 else None,
                panel_object_id=panel_object_id,
                contact_id=_resolve_contact_id(contact, settings),
                channel=_canonical_channel(channel),
                rule_panel_id=rule_panel_id,
                reference_period=reference_period,
            )
            session.add(delivery)
        delivery.status = _delivery_status(result)
        delivery.summary = summary
        delivery.message = message
        delivery.error = _delivery_error(result)
        delivery.attempts = int(result.get("attempts") or 1)
        delivery.provider_response = result
        delivery.trigger_type = trigger_type
        delivery.original_filter_config = original_filter_config
        delivery.resolved_filter_config = resolved_filter_config
        delivery.applied_selections = applied_selections or []
        delivery.dedup_reason = dedup_reason
        session.commit()
    except Exception:
        session.rollback()
        logger.exception(
            "Falha ao registrar historico de notificacao",
            extra={"panel_id": panel_id, "panel_name": "-", "hash_prefix": "-"},
        )
    finally:
        session.close()


def _claim_automatic_delivery(
    *,
    panel_id: int,
    contact: ContactInfo,
    channel: str,
    rule_panel_id: int | None,
    reference_period: str | None,
    settings: Settings,
    bypass_dedup: bool,
    trigger_type: str | None = None,
    original_filter_config: Dict[str, Any] | None = None,
    resolved_filter_config: Dict[str, Any] | None = None,
    applied_selections: List[Dict[str, Any]] | None = None,
) -> tuple[bool, int | None]:
    if bypass_dedup or panel_id <= 0:
        return True, None

    session = _get_db_session(settings)
    if session is None:
        return True, None
    try:
        now = datetime.now(timezone.utc)
        window_minutes = max(int(settings.notification_dedup_window_minutes), 1)
        cutoff = now - timedelta(minutes=window_minutes)
        contact_id = _resolve_contact_id(contact, settings)
        canonical_channel = _canonical_channel(channel)
        query = session.query(NotificationDelivery).filter(
            NotificationDelivery.panel_id == panel_id,
            NotificationDelivery.contact_id == contact_id,
            NotificationDelivery.channel == canonical_channel,
            NotificationDelivery.reference_period == reference_period,
            NotificationDelivery.created_at >= cutoff,
            NotificationDelivery.status.in_(["pending", "sent"]),
        )
        if rule_panel_id is None:
            query = query.filter(NotificationDelivery.rule_panel_id.is_(None))
        else:
            query = query.filter(NotificationDelivery.rule_panel_id == rule_panel_id)
        resolved_signature = json.dumps(
            resolved_filter_config,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        recent_equivalent = any(
            json.dumps(
                item.resolved_filter_config,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            == resolved_signature
            for item in query.all()
        )
        if recent_equivalent:
            dedup_audit = session.query(NotificationDelivery).filter(
                NotificationDelivery.panel_id == panel_id,
                NotificationDelivery.contact_id == contact_id,
                NotificationDelivery.channel == canonical_channel,
                NotificationDelivery.reference_period == reference_period,
                NotificationDelivery.created_at >= cutoff,
                NotificationDelivery.status == "deduplicated",
            )
            if rule_panel_id is None:
                dedup_audit = dedup_audit.filter(NotificationDelivery.rule_panel_id.is_(None))
            else:
                dedup_audit = dedup_audit.filter(NotificationDelivery.rule_panel_id == rule_panel_id)
            has_dedup_audit = any(
                json.dumps(
                    item.resolved_filter_config,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                == resolved_signature
                for item in dedup_audit.all()
            )
            if not has_dedup_audit:
                session.add(
                    NotificationDelivery(
                        panel_id=panel_id,
                        contact_id=contact_id,
                        channel=canonical_channel,
                        status="deduplicated",
                        attempts=0,
                        rule_panel_id=rule_panel_id,
                        reference_period=reference_period,
                        trigger_type=trigger_type,
                        original_filter_config=original_filter_config,
                        resolved_filter_config=resolved_filter_config,
                        applied_selections=applied_selections or [],
                        dedup_reason="recent_equivalent_delivery",
                    )
                )
                session.commit()
            return False, None

        identity = str(contact_id or contact.email or contact.phone_e164 or "unknown")
        bucket_seconds = window_minutes * 60
        bucket = int(now.timestamp()) // bucket_seconds
        key_source = "|".join(
            [
                str(panel_id),
                str(rule_panel_id or ""),
                identity,
                canonical_channel,
                str(reference_period or ""),
                json.dumps(resolved_filter_config or {}, ensure_ascii=False, sort_keys=True),
                str(bucket),
            ]
        )
        delivery = NotificationDelivery(
            panel_id=panel_id,
            contact_id=contact_id,
            channel=canonical_channel,
            status="pending",
            attempts=0,
            rule_panel_id=rule_panel_id,
            reference_period=reference_period,
            dedup_key=hashlib.sha256(key_source.encode("utf-8")).hexdigest(),
            trigger_type=trigger_type,
            original_filter_config=original_filter_config,
            resolved_filter_config=resolved_filter_config,
            applied_selections=applied_selections or [],
        )
        session.add(delivery)
        session.commit()
        session.refresh(delivery)
        return True, delivery.id
    except IntegrityError:
        session.rollback()
        return False, None
    except Exception:
        session.rollback()
        logger.exception(
            "Falha ao reservar envio para deduplicacao",
            extra={"panel_id": panel_id, "panel_name": "-", "hash_prefix": "-"},
        )
        raise
    finally:
        session.close()


def _normalize_channel(value: Optional[str]) -> str | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized in {"whatsapp", "email", "both"}:
        return normalized
    return None


def _channels_for_contact(contact: ContactInfo, forced_channel: Optional[str]) -> list[str]:
    selected = _normalize_channel(forced_channel) or _normalize_channel(contact.preferred_channel)
    if not selected:
        if contact.phone_e164 and contact.email:
            selected = "both"
        elif contact.phone_e164:
            selected = "whatsapp"
        elif contact.email:
            selected = "email"
        else:
            selected = "both"
    return ["whatsapp", "email"] if selected == "both" else [selected]


def _canonical_channel(channel: str) -> str:
    if channel.startswith("whatsapp"):
        return "whatsapp"
    return "email" if channel == "email" else channel


def _resolve_panel_object_pk(panel_id: int, object_id: Optional[str], settings: Settings) -> int | None:
    if not object_id:
        return None
    from utils.database import PanelObject

    session = _get_db_session(settings)
    if session is None:
        return None
    try:
        row = (
            session.query(PanelObject)
            .filter(PanelObject.panel_id == panel_id)
            .filter(PanelObject.object_id == object_id)
            .one_or_none()
        )
        return row.id if row else None
    except Exception:
        return None
    finally:
        session.close()


# ----------------------------- Helpers de email ----------------------- #
def _escape_html(value: Any) -> str:
    return str(value or "").replace("<", "&lt;").replace(">", "&gt;")


def _extract_cell_display_value(cell: Any) -> str:
    if isinstance(cell, dict):
        if cell.get("qText") not in (None, ""):
            return str(cell.get("qText"))
        if cell.get("qNum") not in (None, ""):
            return str(cell.get("qNum"))
        if cell.get("text") not in (None, ""):
            return str(cell.get("text"))
        if cell.get("num") not in (None, ""):
            return str(cell.get("num"))
    text = str(cell or "").strip()
    return text


def _format_hypercube_preview_html(raw: Dict[str, Any], *, max_rows: int = 5) -> str | None:
    rows = raw.get("rows")
    if not isinstance(rows, list) or not rows:
        return None

    pivot_preview = raw.get("pivot_preview") or {}
    dimensions = [item for item in (raw.get("dimensions") or []) if isinstance(item, dict)]
    row_header_title = str(dimensions[0].get("title") or "Linha") if dimensions else "Linha"
    column_headers = [str(value) for value in (pivot_preview.get("column_headers") or []) if str(value).strip()]
    if not column_headers:
        measure_defs = [str(item.get("title") or "").strip() for item in (raw.get("measures") or []) if isinstance(item, dict)]
        fallback_headers = [value for value in measure_defs if value]
        if fallback_headers:
            column_headers = fallback_headers
    if not bool(raw.get("is_pivot")) and not column_headers:
        return None
    if not column_headers:
        first_row = rows[0] if isinstance(rows[0], dict) else {}
        inferred = [str(key) for key in first_row.keys() if str(key) != row_header_title]
        column_headers = inferred
    if not column_headers:
        return None

    rendered_rows: list[str] = []
    for row in rows[:max_rows]:
        if not isinstance(row, dict):
            continue
        left_cell = _extract_cell_display_value(row.get(row_header_title))
        cells = [f"<td style=\"padding:6px 8px; border:1px solid #ddd;\">{_escape_html(left_cell or '-')}</td>"]
        for header in column_headers:
            cell_value = _extract_cell_display_value(row.get(header))
            cells.append(
                f"<td style=\"padding:6px 8px; border:1px solid #ddd; text-align:right;\">{_escape_html(cell_value)}</td>"
            )
        rendered_rows.append("<tr>" + "".join(cells) + "</tr>")

    if not rendered_rows:
        return None

    header_cells = [
        f"<th style=\"padding:6px 8px; border:1px solid #ddd; text-align:left;\">{_escape_html(row_header_title)}</th>"
    ]
    for header in column_headers:
        header_cells.append(
            f"<th style=\"padding:6px 8px; border:1px solid #ddd; text-align:left;\">{_escape_html(header)}</th>"
        )

    return (
        "<table style=\"border-collapse:collapse; width:100%; margin-top:6px; font-size:12px;\">"
        "<thead><tr style=\"background:#f8f8f8;\">"
        + "".join(header_cells)
        + "</tr></thead><tbody>"
        + "".join(rendered_rows)
        + "</tbody></table>"
    )


def _format_hypercube_preview(raw: Dict[str, Any], *, object_id: str, object_name: str) -> Dict[str, str] | None:
    rows = raw.get("rows")
    if not isinstance(rows, list):
        logger.info(
            "Fallback Sem leitura para hypercube object_id=%s object_name=%s motivo=%s",
            object_id or "-",
            object_name or "-",
            "rows_ausentes",
        )
        return None

    object_type = str(raw.get("object_type") or raw.get("type") or "hypercube").strip()
    dimensions = [str(item.get("title") or f"dimension_{index + 1}") for index, item in enumerate(raw.get("dimensions") or []) if isinstance(item, dict)]
    measures = [str(item.get("title") or f"measure_{index + 1}") for index, item in enumerate(raw.get("measures") or []) if isinstance(item, dict)]
    pivot_preview = raw.get("pivot_preview") or {}
    pivot_columns = [str(value) for value in (pivot_preview.get("column_headers") or []) if str(value).strip()]
    preview_lines = [
        "Leitura tabular capturada",
        f"Tipo: {object_type}",
        f"Linhas: {len(rows)}",
        f"Dimensoes: {', '.join(dimensions) if dimensions else '-'}",
        f"Medidas: {', '.join(measures) if measures else '-'}",
    ]
    if pivot_columns:
        preview_lines.append(f"Colunas: {', '.join(pivot_columns)}")

    preview_count = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        cells = []
        for key, value in row.items():
            cell_text = _extract_cell_display_value(value)
            if not cell_text:
                continue
            cells.append(f"{key}={cell_text}")
        if not cells:
            continue
        preview_count += 1
        preview_lines.append(f"{preview_count}. " + " | ".join(cells[:8]))
        if preview_count >= 3:
            break

    if preview_count == 0:
        preview_lines.append("Preview: sem linhas legiveis")

    logger.info(
        "Hypercube renderizado para notificacao object_id=%s object_name=%s object_type=%s rows=%s preview_rows=%s",
        object_id or "-",
        object_name or "-",
        object_type,
        len(rows),
        preview_count,
    )
    return {
        "text": "\n".join(preview_lines),
        "html": _format_hypercube_preview_html(raw, max_rows=5) or "",
    }


def _semantic_snapshot_shape(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        return {"kind": type(raw).__name__}

    baseline = raw.get("baseline")
    scenarios = raw.get("scenarios")
    objects_direct = raw.get("objects")

    return {
        "top_keys": sorted(str(key) for key in raw.keys()),
        "baseline_keys": sorted(str(key) for key in baseline.keys())[:20] if isinstance(baseline, dict) else [],
        "scenario_names": sorted(str(key) for key in scenarios.keys()) if isinstance(scenarios, dict) else [],
        "objects_keys": sorted(str(key) for key in objects_direct.keys())[:20] if isinstance(objects_direct, dict) else [],
    }


def _is_semantic_object_payload(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    return any(
        key in value
        for key in ("type", "object_type", "value", "rows", "id", "title", "name", "expression", "definition", "expr", "result", "layout")
    )


def _iter_semantic_object_candidates(sem_map: dict[str, Any]):
    for key, value in (sem_map or {}).items():
        if not isinstance(value, dict):
            continue
        yield key, value
        if str(key).strip().lower() in {"baseline", "objects"}:
            for nested_key, nested_value in value.items():
                if isinstance(nested_value, dict):
                    yield nested_key, nested_value


def _extract_object_rows(payload: WebhookPayload, settings: Settings) -> list[dict[str, Any]]:
    """
    Extrai linhas de objetos/KPIs do painel:
    Prioridade:
      1) payload.semantic_snapshot
      2) panel_semantic_snapshots (DB)
      3) payload.current_snapshot.manifest
    """
    rows: list[dict[str, Any]] = []

    # 1) Semantic snapshot (payload ou banco)
    semantic_raw = payload.semantic_snapshot or _load_semantic_snapshot_from_db(payload.panel.id, settings) or {}
    logger.info(
        "Semantic payload recebido no webhook panel_id=%s shape=%s",
        payload.panel.id,
        _semantic_snapshot_shape(semantic_raw),
    )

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

    def _value_text(raw: Any, *, object_id: str = "", object_name: str = "") -> tuple[str, str | None]:
        """
        Converte valores do snapshot para texto.
        Aceita:
          - {"qText": "..."} / {"qNum": 123}
          - {"value": {"qText":...}} / {"value": "..."}
          - números/strings
        """
        if raw is None:
            return "Sem leitura", None

        if isinstance(raw, dict):
            # se vier embrulhado
            if "value" in raw:
                raw = raw.get("value")

            if isinstance(raw, dict):
                if isinstance(raw.get("rows"), list):
                    rendered_hypercube = _format_hypercube_preview(
                        raw,
                        object_id=object_id,
                        object_name=object_name,
                    )
                    if rendered_hypercube:
                        return rendered_hypercube.get("text", "Sem leitura"), rendered_hypercube.get("html")

                # padrões Qlik
                if raw.get("qText") not in (None, ""):
                    return str(raw.get("qText")), None
                if raw.get("qNum") not in (None, ""):
                    return str(raw.get("qNum")), None
                # genérico
                if raw.get("text") not in (None, ""):
                    return str(raw.get("text")), None
                if raw.get("label") not in (None, ""):
                    return str(raw.get("label")), None
                if raw.get("result") not in (None, ""):
                    return str(raw.get("result")), None
                if raw.get("value") not in (None, ""):
                    return str(raw.get("value")), None

            # se for dict estranho, tenta serializar curto
            try:
                s = json.dumps(raw, ensure_ascii=False)
                if len(s) <= 120:
                    return s, None
                logger.info(
                    "Fallback Sem leitura para objeto object_id=%s object_name=%s motivo=%s",
                    object_id or "-",
                    object_name or "-",
                    "dict_longo_sem_renderizador",
                )
                return "Sem leitura", None
            except Exception:
                logger.info(
                    "Fallback Sem leitura para objeto object_id=%s object_name=%s motivo=%s",
                    object_id or "-",
                    object_name or "-",
                    "serializacao_falhou",
                )
                return "Sem leitura", None

        # primitives
        txt = str(raw).strip()
        return (txt if txt else "Sem leitura"), None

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

        for candidate_key, candidate_value in _iter_semantic_object_candidates(sem_map):
            if not _is_semantic_object_payload(candidate_value):
                continue
            candidate_id = _norm(candidate_value.get("id") or candidate_key)
            candidate_title = _norm(candidate_value.get("title") or candidate_value.get("name") or candidate_key)
            if oid and candidate_id.lower() == oid.lower():
                return candidate_value
            if nm and candidate_title.lower() == nm.lower():
                return candidate_value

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
                if raw_value is None and isinstance(info.get("rows"), list):
                    raw_value = info

            current_value_text, current_value_html = _value_text(raw_value, object_id=obj_id, object_name=name)
            if (not raw_value or current_value_text == "Sem leitura") and manifest_entry:
                if expr_text == "Sem leitura":
                    expr_text = _norm(manifest_entry.get("definition")) or "Sem leitura"
                raw_value = manifest_entry.get("value")
                current_value_text, current_value_html = _value_text(raw_value, object_id=obj_id, object_name=name)

            if isinstance(info, dict) and info.get("type") == "hypercube":
                expr_text = (
                    _norm(info.get("object_type") or info.get("type"))
                    or "hypercube"
                )

            value_text = current_value_text
            title = name if not scenario_label else f"{name} ({scenario_label})"

            logger.info(
                "Objeto preparado para email object_id=%s title=%s expression=%s value_preview=%s",
                obj_id or name,
                title,
                expr_text,
                value_text[:200],
            )

            rows.append(
                {
                    "id": obj_id or name,
                    "title": title,
                    "expression": expr_text,
                    "value": value_text,
                    "value_html": current_value_html,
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
            if kk.lower() in {"baseline", "scenarios", "objects"}:
                logger.info(
                    "Container semantico ignorado no email key=%s motivo=%s",
                    kk,
                    "container_key",
                )
                continue
            if not isinstance(v, dict):
                continue
            if not _is_semantic_object_payload(v):
                logger.info(
                    "Entrada semantica ignorada no email key=%s motivo=%s",
                    kk,
                    "payload_nao_objeto",
                )
                continue
            title_base = _norm(v.get("title") or v.get("name") or kk)
            title = title_base if not scenario_label else f"{title_base} ({scenario_label})"
            raw_value = v.get("value") or v.get("result") or (v if isinstance(v.get("rows"), list) else None)
            value_text, value_html = _value_text(raw_value, object_id=kk, object_name=title_base)
            expr_text = _norm(v.get("expression") or v.get("definition") or v.get("expr") or v.get("object_type") or v.get("type")) or "Sem leitura"
            logger.info(
                "Objeto extra preparado para email object_id=%s title=%s expression=%s value_preview=%s",
                kk,
                title,
                expr_text,
                value_text[:200],
            )
            rows.append({"id": kk, "title": title, "expression": expr_text, "value": value_text, "value_html": value_html})
            # evita duplicar se houver mais de uma key representando o mesmo indicador
            seen.add(kk)

    for label, sem_map in scenario_maps:
        if isinstance(sem_map, dict) and sem_map:
            _append_rows_from_semantic(sem_map, label)

    if rows:
        logger.info(
            "Linhas finais do email panel_id=%s rows=%s titles=%s",
            payload.panel.id,
            len(rows),
            [row.get("title") for row in rows],
        )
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
                    "value": _value_text(entry.get("value"))[0],
                }
            )

    logger.info(
        "Linhas finais do email via manifest panel_id=%s rows=%s titles=%s",
        payload.panel.id,
        len(rows),
        [row.get("title") for row in rows],
    )
    return rows


def _render_objects_table_simple(rows: list[dict[str, Any]]) -> str:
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
        title = _escape_html(r.get("title") or "-")
        value_html_raw = r.get("value_html")
        if isinstance(value_html_raw, str) and value_html_raw.strip():
            body_rows.append(
                f"""
        <tr>
          <td style="padding:8px 10px; border:1px solid #ddd;">{title}</td>
          <td style="padding:8px 10px; border:1px solid #ddd; text-align:left; white-space:normal;">{value_html_raw}</td>
        </tr>
        """
            )
            continue
        value = _escape_html(r.get("value") or "Sem leitura").replace("\n", "<br>")
        is_multiline = "<br>" in value
        value_style = "padding:8px 10px; border:1px solid #ddd; text-align:left; white-space:normal;" if is_multiline else "padding:8px 10px; border:1px solid #ddd; text-align:right;"
        value_html = f"<div style=\"white-space:pre-wrap;\">{value}</div>" if is_multiline else f"<strong>{value}</strong>"
        body_rows.append(
            f"""
        <tr>
          <td style="padding:8px 10px; border:1px solid #ddd;">{title}</td>
          <td style="{value_style}">{value_html}</td>
        </tr>
        """
        )
    footer = "\n      </tbody>\n    </table>"
    return header + "".join(body_rows) + footer


def _render_email_body(
    *,
    panel_name: str,
    summary: str,
    objects_section: str,
    insights: List[str],
    reference: str,
    timestamp: str,
) -> str:
    safe_panel_name = _escape_html(panel_name)
    safe_summary = _escape_html(summary).replace("\n", "<br>")
    insights_section = ""
    if insights:
        insight_items = "".join(f"<li>{_escape_html(item)}</li>" for item in insights[:5])
        insights_section = f"<h2>Principais observações</h2><ul>{insight_items}</ul>"

    return (
        "<html><body style=\"font-family:Arial,sans-serif; color:#1f2937; line-height:1.5;\">"
        f"<h1 style=\"font-size:22px;\">Update: {safe_panel_name}</h1>"
        f"<p>Segue o acompanhamento atualizado do painel <strong>{safe_panel_name}</strong>.</p>"
        f"<h2>Resumo</h2><p>{safe_summary}</p>"
        f"{objects_section}"
        f"{insights_section}"
        f"<hr><p><small>Referência: {_escape_html(reference)} | {_escape_html(timestamp)}</small></p>"
        "</body></html>"
    )


# ----------------------------- WhatsApp -------------------------------- #
def _build_whatsapp_text(
    panel_name: str,
    summary: str,
    observations: str,
    reference: str,
    timestamp: str,
) -> str:
    parts = [
        f"Update: *{panel_name}*",
        f"Segue o acompanhamento atualizado do painel {panel_name}.",
        f"Resumo:\n{summary}",
    ]
    if observations:
        parts.append(f"Principais observações:\n{observations}")
    parts.append(f"Referência: {reference} | {timestamp}")
    return "\n\n".join(parts)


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
    observations: str,
    reference: str,
    ts_local: str,
    context: Dict[str, Any],
    settings: Settings,
) -> Dict[str, Any]:
    headers = _whatsapp_headers(settings)
    log_context = {**context, "phone": to_e164}
    if headers is None:
        logger.info("Pulando WhatsApp (sem credenciais validas)", extra=log_context)
        return {"status": "skipped_missing_whatsapp_credentials"}

    body_text = _build_whatsapp_text(panel_name, resumo, observations, reference, ts_local)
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

    changes = summarize_diff(payload.diff)
    if payload.semantic_diff:
        changes = payload.semantic_diff + changes
    internal_top_lines = "\n".join(f"- {item}" for item in changes[:3]) or "- Sem detalhes adicionais"
    if len(changes) > 3:
        internal_top_lines += f"\n(+{len(changes) - 3} itens adicionais)"

    manual_notification = _is_manual_notification(payload)
    relevant_insights = _public_insights(changes)
    generated_summary = None
    if relevant_insights and not manual_notification:
        prompt = build_prompt_from_insights(panel, relevant_insights, payload.instrucoes)
        candidate_summary = await call_gemini(prompt, context, settings)
        if candidate_summary and _is_public_content(candidate_summary):
            generated_summary = candidate_summary.strip()

    resumo = generated_summary or _professional_summary(panel_name)
    visible_insights = relevant_insights[:5] if generated_summary and not manual_notification else []
    public_observations = "\n".join(f"- {item}" for item in visible_insights)
    template_observations = public_observations or "Indicadores atualizados conforme os filtros configurados."

    reference = _reference_label(payload)
    ts_local = _local_timestamp(settings)

    wa_ok = _has_whatsapp_credentials(settings)
    if not wa_ok:
        logger.info("Pulando WhatsApp (sem credenciais validas)", extra=context)

    contacts = payload.authorized_contacts or []
    if not contacts and settings.destination_phone:
        contacts = [ContactInfo(phone_e164=settings.destination_phone, preferred_channel="whatsapp")]

    panel_object_pk = _resolve_panel_object_pk(panel.id, payload.rule_object_id, settings)
    deliveries: List[Dict[str, Any]] = []
    for contact in contacts:
        results: Dict[str, Any] = {}
        delivery_results: Dict[str, Dict[str, Any]] = {}
        reservation_ids: Dict[str, int | None] = {}
        selected_channels = _channels_for_contact(contact, payload.notification_channel)

        def reserve(channel: str) -> bool:
            allowed, delivery_id = _claim_automatic_delivery(
                panel_id=panel.id,
                contact=contact,
                channel=channel,
                rule_panel_id=payload.notification_rule_id,
                reference_period=payload.reference_period,
                settings=settings,
                bypass_dedup=payload.bypass_dedup,
                trigger_type=payload.trigger_type,
                original_filter_config=payload.filter_config,
                resolved_filter_config=payload.resolved_filter_config,
                applied_selections=payload.applied_selections,
            )
            if allowed:
                reservation_ids[channel] = delivery_id
                return True
            logger.info(
                "Envio ignorado por deduplicacao.",
                extra={**context, "channel": channel, "contact_id": contact.contact_id},
            )
            results[channel] = {"status": "deduplicated", "reason": "recent_equivalent_delivery"}
            return False

        # WhatsApp
        if "whatsapp" in selected_channels and contact.phone_e164 and wa_ok and reserve("whatsapp"):
            template_vars = [panel_name, template_observations, resumo[:900], reference, ts_local]
            template_result = await send_whatsapp_template(contact.phone_e164, template_vars, context, settings)
            template_result["attempts"] = 1
            results["whatsapp_template"] = template_result
            if template_result.get("status") != "ok":
                text_result = await send_whatsapp_text(
                    contact.phone_e164,
                    panel_name,
                    resumo[:1000],
                    public_observations,
                    reference,
                    ts_local,
                    context,
                    settings,
                )
                text_result["attempts"] = 2
                text_result["template_result"] = template_result
                results["whatsapp_text_fallback"] = text_result
        elif "whatsapp" in selected_channels and contact.phone_e164 and not wa_ok:
            results["whatsapp_template"] = {
                "status": "error",
                "error": "missing_whatsapp_credentials",
                "user_message": "WhatsApp não está configurado corretamente.",
            }
        elif "whatsapp" in selected_channels and not contact.phone_e164:
            results["whatsapp_template"] = {
                "status": "error",
                "error": "missing_phone",
                "user_message": "Contato sem telefone para envio por WhatsApp.",
            }

        whatsapp_result = results.get("whatsapp_text_fallback") or results.get("whatsapp_template")
        if isinstance(whatsapp_result, dict):
            delivery_results["whatsapp"] = whatsapp_result

        # Email
        if "email" in selected_channels and contact.email and reserve("email"):
            subject = f"Update: {panel_name}"

            object_rows = _extract_object_rows(payload, settings)
            objects_table = _render_objects_table_simple(object_rows) if object_rows else ""
            objects_section = f"<h2>Indicadores do painel</h2>{objects_table}" if objects_table else ""

            body_html = _render_email_body(
                panel_name=panel_name,
                summary=resumo,
                objects_section=objects_section,
                insights=visible_insights,
                reference=reference,
                timestamp=ts_local,
            )
            results["email"] = await send_email_notification(contact.email, subject, body_html, context, settings)
        elif "email" in selected_channels and not contact.email:
            results["email"] = {
                "status": "error",
                "error": "missing_email",
                "user_message": "Contato sem e-mail para envio por e-mail.",
            }

        email_result = results.get("email")
        if isinstance(email_result, dict) and email_result.get("status") != "deduplicated":
            delivery_results["email"] = email_result

        if delivery_results:
            for channel_name, result in delivery_results.items():
                _record_delivery(
                    panel_id=panel.id,
                    panel_object_id=panel_object_pk,
                    contact=contact,
                    channel=channel_name,
                    result=result,
                    summary=resumo,
                    message=internal_top_lines,
                    settings=settings,
                    delivery_id=reservation_ids.get(channel_name),
                    rule_panel_id=payload.notification_rule_id,
                    reference_period=payload.reference_period,
                    trigger_type=payload.trigger_type,
                    original_filter_config=payload.filter_config,
                    resolved_filter_config=payload.resolved_filter_config,
                    applied_selections=payload.applied_selections,
                    dedup_reason="manual_forced" if payload.manual_force else None,
                )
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
