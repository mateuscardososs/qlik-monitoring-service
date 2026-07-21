from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse
from sqlalchemy import and_, desc, func, select
from sqlalchemy.orm import Session

from api.admin_auth import (
    clear_admin_cookie,
    check_login_rate_limit,
    create_session_token,
    clear_login_rate_limit,
    get_current_admin,
    get_db_session,
    seed_admin_user,
    set_admin_cookie,
    validate_admin_configuration,
    verify_password,
)
from api.admin_schemas import (
    ConfirmedSendRequest,
    ContactIn,
    ContactPatch,
    LoginRequest,
    NotificationRuleIn,
    NotificationRulePatch,
    NotificationControlPatch,
    PanelIn,
    PanelObjectIn,
    PanelObjectPatch,
    PanelPatch,
    PermissionIn,
    PermissionPatch,
)
from configs.settings import PermissionLevel, Settings, get_settings
from qlik.engine_client import QlikEngineClient, QlikSelectionError
from qlik.filter_diagnostics import diagnose_filters
from qlik.notification_service import WebhookNotificationService
from qlik.semantic_diff import compute_semantic_diff
from qlik.semantic_snapshot import capture_semantic_snapshot, resolve_dynamic_filter_tokens
from utils.database import (
    AdminUser,
    Contact,
    ContactPanelPermission,
    NotificationDelivery,
    NotificationControl,
    Panel,
    PanelHash,
    PanelNotificationRule,
    PanelObject,
    PanelSemanticSnapshot,
    PanelSnapshot,
    SystemRun,
    create_all,
    init_engine,
)
from utils.repo import Repo
from utils.notification_control import get_notification_control

router = APIRouter()
api = APIRouter(prefix="/admin/api", tags=["admin"], dependencies=[Depends(get_current_admin)])
public_api = APIRouter(prefix="/admin/api", tags=["admin-auth"])
logger = logging.getLogger("admin")

STATIC_DIR = Path(__file__).resolve().parent / "admin_static"


def bootstrap_admin(settings: Settings) -> None:
    validate_admin_configuration(settings)
    init_engine(settings.database_url)
    if settings.environment.lower() not in {"prod", "production"}:
        create_all()
    seed_admin_user(settings)


def _model_dict(obj: Any, fields: list[str]) -> dict[str, Any]:
    return {field: getattr(obj, field) for field in fields}


def _panel_payload(panel: Panel, db: Session) -> dict[str, Any]:
    latest_hash = db.execute(select(PanelHash).where(PanelHash.panel_id == panel.id)).scalar_one_or_none()
    return {
        **_model_dict(
            panel,
            [
                "id",
                "name",
                "description",
                "file_name",
                "qlik_app_id",
                "filter_config",
                "min_permission_level",
                "schedule_cron",
                "last_scheduled_notification_at",
                "created_at",
                "updated_at",
                "is_active",
                "notifications_paused",
            ],
        ),
        "hash": latest_hash.sha256 if latest_hash else None,
    }


def _contact_payload(contact: Contact) -> dict[str, Any]:
    return _model_dict(
        contact,
        [
            "id",
            "name",
            "phone_e164",
            "email",
            "role",
            "department",
            "preferred_channel",
            "is_active",
            "created_at",
            "updated_at",
        ],
    )


def _permission_payload(permission: ContactPanelPermission) -> dict[str, Any]:
    return {
        "id": permission.id,
        "panel_id": permission.panel_id,
        "contact_id": permission.contact_id,
        "permission_level": permission.permission_level,
        "summary_mode": permission.summary_mode,
        "is_active": permission.is_active,
        "contact": _contact_payload(permission.contact) if permission.contact else None,
    }


def _rule_payload(rule: PanelNotificationRule, db: Session | None = None) -> dict[str, Any]:
    payload = _model_dict(
        rule,
        [
            "panel_id",
            "frequency",
            "last_sent_at",
            "interval_seconds",
            "object_id",
            "channel",
            "cron_expression",
            "send_if_no_change",
            "is_active",
            "notifications_paused",
            "last_checked_at",
            "next_run_at",
        ],
    )
    if db is not None:
        panel = db.get(Panel, rule.panel_id)
        payload["panel_name"] = panel.name if panel else None
        payload["recipient_count"] = db.scalar(
            select(func.count())
            .select_from(ContactPanelPermission)
            .join(Contact, Contact.id == ContactPanelPermission.contact_id)
            .where(ContactPanelPermission.panel_id == rule.panel_id)
            .where(ContactPanelPermission.is_active.is_(True))
            .where(Contact.is_active.is_(True))
        ) or 0
        last_dedup = db.execute(
            select(NotificationDelivery)
            .where(NotificationDelivery.rule_panel_id == rule.panel_id)
            .where(NotificationDelivery.status == "deduplicated")
            .order_by(desc(NotificationDelivery.created_at))
            .limit(1)
        ).scalar_one_or_none()
        payload["last_deduplicated_at"] = last_dedup.created_at if last_dedup else None
    return payload


_SENSITIVE_KEYS = ("token", "password", "secret", "authorization", "certificate", "client_key")


def _sanitize_for_admin(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): "[oculto]" if any(marker in str(key).lower() for marker in _SENSITIVE_KEYS) else _sanitize_for_admin(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_sanitize_for_admin(item) for item in value]
    return value


def _semantic_snapshot_has_values(snapshot: Any) -> bool:
    if not isinstance(snapshot, dict):
        return False
    baseline = snapshot.get("baseline")
    if isinstance(baseline, dict) and any(isinstance(value, dict) and value for value in baseline.values()):
        return True
    scenarios = snapshot.get("scenarios")
    if isinstance(scenarios, dict):
        for scenario in scenarios.values():
            if isinstance(scenario, dict) and any(isinstance(value, dict) and value for value in scenario.values()):
                return True
    return False


def _active_object_config(db: Session, panel_id: int) -> list[dict[str, Any]]:
    records = db.execute(
        select(PanelObject)
        .where(PanelObject.panel_id == panel_id)
        .where(PanelObject.is_active.is_(True))
        .order_by(PanelObject.position, PanelObject.name)
    ).scalars().all()
    return [
        {
            "id": item.object_id,
            "type": item.object_type,
            "name": item.name or item.object_id,
            "position": item.position,
        }
        for item in records
    ]


def _filter_audit_context(panel: Panel) -> dict[str, Any]:
    original = panel.filter_config or {}
    resolved = resolve_dynamic_filter_tokens(original)
    return {
        "filter_config": original,
        "resolved_filter_config": resolved,
        "applied_selections": resolved.get("selections") or [],
    }


def _json_signature(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _recent_equivalent_manual_deliveries(
    db: Session,
    *,
    panel_id: int,
    contact_ids: list[int],
    resolved_filter_config: dict[str, Any],
    window_minutes: int,
) -> list[NotificationDelivery]:
    if not contact_ids:
        return []
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=max(window_minutes, 1))
    candidates = db.execute(
        select(NotificationDelivery)
        .where(NotificationDelivery.panel_id == panel_id)
        .where(NotificationDelivery.contact_id.in_(contact_ids))
        .where(NotificationDelivery.channel == "email")
        .where(NotificationDelivery.trigger_type == "manual")
        .where(NotificationDelivery.status == "sent")
        .where(NotificationDelivery.created_at >= cutoff)
        .order_by(desc(NotificationDelivery.created_at))
    ).scalars().all()
    expected = _json_signature(resolved_filter_config)
    return [item for item in candidates if _json_signature(item.resolved_filter_config) == expected]


def _delivery_payload(delivery: NotificationDelivery) -> dict[str, Any]:
    return {
        "id": delivery.id,
        "panel_id": delivery.panel_id,
        "panel_object_id": delivery.panel_object_id,
        "contact_id": delivery.contact_id,
        "rule_panel_id": delivery.rule_panel_id,
        "reference_period": delivery.reference_period,
        "trigger_type": delivery.trigger_type,
        "original_filter_config": delivery.original_filter_config,
        "resolved_filter_config": delivery.resolved_filter_config,
        "applied_selections": delivery.applied_selections or [],
        "dedup_reason": delivery.dedup_reason,
        "channel": delivery.channel,
        "status": delivery.status,
        "summary": delivery.summary,
        "message": delivery.message,
        "error": delivery.error,
        "attempts": delivery.attempts,
        "provider_response": _sanitize_for_admin(delivery.provider_response),
        "created_at": delivery.created_at,
        "panel_name": delivery.panel.name if delivery.panel else None,
        "object_name": delivery.panel_object.name if delivery.panel_object else None,
        "object_id": delivery.panel_object.object_id if delivery.panel_object else None,
        "contact_name": delivery.contact.name if delivery.contact else None,
        "contact_email": delivery.contact.email if delivery.contact else None,
        "contact_phone": delivery.contact.phone_e164 if delivery.contact else None,
    }


def _friendly_error(message: str) -> HTTPException:
    return HTTPException(status_code=400, detail=message)


def _validate_contact_state(contact: Contact) -> None:
    channel = (contact.preferred_channel or "both").lower()
    if not contact.phone_e164 and not contact.email:
        raise _friendly_error("Informe telefone ou e-mail.")
    if channel == "whatsapp" and not contact.phone_e164:
        raise _friendly_error("Canal WhatsApp exige telefone.")
    if channel == "email" and not contact.email:
        raise _friendly_error("Canal e-mail exige e-mail.")
    if channel == "both" and (not contact.phone_e164 or not contact.email):
        raise _friendly_error("Canal ambos exige telefone e e-mail.")


def _validate_rule_payload(db: Session, payload: NotificationRuleIn | NotificationRulePatch, panel_id: int | None = None) -> None:
    resolved_panel_id = panel_id if panel_id is not None else getattr(payload, "panel_id", None)
    if resolved_panel_id is None or db.get(Panel, resolved_panel_id) is None:
        raise _friendly_error("Regra deve estar vinculada a um painel existente.")
    if getattr(payload, "cron_expression", None):
        raise _friendly_error("Cron por regra ainda não está habilitado. Use frequência ou intervalo.")
    object_id = getattr(payload, "object_id", None)
    if object_id:
        obj = (
            db.query(PanelObject)
            .filter(PanelObject.panel_id == resolved_panel_id)
            .filter(PanelObject.object_id == object_id)
            .one_or_none()
        )
        if obj is None:
            raise _friendly_error("Objeto informado não pertence ao painel.")
        if not obj.is_active:
            raise _friendly_error("Objeto informado está inativo.")
    frequency = getattr(payload, "frequency", None)
    interval = getattr(payload, "interval_seconds", None)
    if frequency == "interval" and (interval is None or interval <= 0):
        raise _friendly_error("Regras por intervalo exigem intervalo em segundos positivo.")


@router.get("/admin", include_in_schema=False)
async def admin_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@public_api.post("/auth/login")
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    check_login_rate_limit(request, payload.username)
    user = db.execute(select(AdminUser).where(AdminUser.username == payload.username)).scalar_one_or_none()
    if user is None or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Usuario ou senha invalidos.")
    clear_login_rate_limit(request, payload.username)
    try:
        token = create_session_token(user.username, settings)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    set_admin_cookie(response, token, settings)
    return {"status": "ok", "user": {"id": user.id, "username": user.username}}


@public_api.post("/auth/logout")
async def logout(response: Response) -> dict[str, str]:
    clear_admin_cookie(response)
    return {"status": "ok"}


@api.get("/auth/me")
async def me(admin: AdminUser = Depends(get_current_admin)) -> dict[str, Any]:
    return {"id": admin.id, "username": admin.username}


@api.get("/dashboard")
async def dashboard(db: Session = Depends(get_db_session)) -> dict[str, Any]:
    notification_control = get_notification_control(db, create=True)
    db.commit()
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    counts = {
        "panels": db.scalar(select(func.count()).select_from(Panel)) or 0,
        "panels_active": db.scalar(select(func.count()).select_from(Panel).where(Panel.is_active.is_(True))) or 0,
        "objects": db.scalar(select(func.count()).select_from(PanelObject)) or 0,
        "objects_active": db.scalar(select(func.count()).select_from(PanelObject).where(PanelObject.is_active.is_(True))) or 0,
        "contacts": db.scalar(select(func.count()).select_from(Contact)) or 0,
        "contacts_active": db.scalar(select(func.count()).select_from(Contact).where(Contact.is_active.is_(True))) or 0,
        "deliveries": db.scalar(select(func.count()).select_from(NotificationDelivery)) or 0,
        "deliveries_today": db.scalar(
            select(func.count()).select_from(NotificationDelivery)
            .where(NotificationDelivery.created_at >= today)
            .where(NotificationDelivery.status == "sent")
        ) or 0,
    }
    recent_deliveries = db.execute(
        select(NotificationDelivery).order_by(desc(NotificationDelivery.created_at)).limit(8)
    ).scalars().all()
    latest_runs = db.execute(
        select(SystemRun).order_by(desc(SystemRun.started_at)).limit(8)
    ).scalars().all()
    errors = db.execute(
        select(NotificationDelivery)
        .where(NotificationDelivery.status == "error")
        .order_by(desc(NotificationDelivery.created_at))
        .limit(8)
    ).scalars().all()
    return {
        "counts": counts,
        "recent_deliveries": [_delivery_payload(item) for item in recent_deliveries],
        "latest_runs": [
            _model_dict(item, ["id", "process_name", "started_at", "finished_at", "status", "error", "details"])
            for item in latest_runs
        ],
        "recent_errors": [_delivery_payload(item) for item in errors],
        "upcoming_rules": [
            _rule_payload(item, db)
            for item in db.execute(
                select(PanelNotificationRule)
                .where(PanelNotificationRule.is_active.is_(True))
                .where(PanelNotificationRule.notifications_paused.is_(False))
                .order_by(PanelNotificationRule.next_run_at.asc().nullslast())
                .limit(5)
            ).scalars().all()
        ],
        "notification_control": {
            "notifications_paused": notification_control.notifications_paused,
            "updated_at": notification_control.updated_at,
        },
    }


@api.get("/notification-control")
async def get_notification_control_state(db: Session = Depends(get_db_session)) -> dict[str, Any]:
    control = get_notification_control(db, create=True)
    db.commit()
    db.refresh(control)
    return {
        "notifications_paused": control.notifications_paused,
        "updated_at": control.updated_at,
    }


@api.patch("/notification-control")
async def update_notification_control_state(
    payload: NotificationControlPatch,
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    control = get_notification_control(db, create=True)
    control.notifications_paused = payload.notifications_paused
    db.commit()
    db.refresh(control)
    logger.warning(
        "Controle global de notificacoes alterado paused=%s",
        control.notifications_paused,
    )
    return {
        "notifications_paused": control.notifications_paused,
        "updated_at": control.updated_at,
    }


@api.get("/system/status")
async def system_status(settings: Settings = Depends(get_settings), db: Session = Depends(get_db_session)) -> dict[str, Any]:
    required = {
        "SCANNER_TOKEN": bool(settings.scanner_token),
        "DATABASE_URL": bool(settings.database_url),
        "QLIK_HOST": bool(settings.qlik_host),
        "QLIK_CLIENT_CERT": bool(settings.qlik_client_cert),
        "QLIK_CLIENT_KEY": bool(settings.qlik_client_key),
        "QLIK_ROOT_CERT": bool(settings.qlik_root_cert),
        "GEMINI_API_KEY": bool(settings.gemini_api_key),
        "META_PERMANENT_TOKEN": bool(settings.meta_permanent_token),
        "META_PHONE_NUMBER_ID": bool(settings.meta_phone_number_id),
        "SMTP_USERNAME": bool(settings.smtp_username),
        "SMTP_PASSWORD": bool(settings.smtp_password),
        "ADMIN_USERNAME": bool(settings.admin_username),
        "ADMIN_PASSWORD": bool(settings.admin_password),
        "ADMIN_SECRET_KEY": bool(settings.admin_secret_key),
    }
    latest_runs = db.execute(
        select(SystemRun).order_by(desc(SystemRun.started_at)).limit(10)
    ).scalars().all()
    return {
        "webhook": "online",
        "database": "online",
        "qlik_configured": bool(settings.qlik_host),
        "whatsapp_configured": bool(settings.meta_permanent_token and settings.meta_phone_number_id),
        "smtp_configured": bool(settings.smtp_username and settings.smtp_password),
        "gemini_configured": bool(settings.gemini_api_key),
        "environment": settings.environment,
        "app_timezone": settings.app_timezone or settings.tz,
        "cron_timezone": "UTC",
        "notification_dedup_window_minutes": settings.notification_dedup_window_minutes,
        "required_env": required,
        "runs": [
            _model_dict(item, ["id", "process_name", "started_at", "finished_at", "status", "error", "details"])
            for item in latest_runs
        ],
    }


@api.get("/panels")
async def list_panels(db: Session = Depends(get_db_session)) -> list[dict[str, Any]]:
    panels = db.execute(select(Panel).order_by(Panel.name)).scalars().all()
    return [_panel_payload(panel, db) for panel in panels]


@api.post("/panels")
async def create_panel(payload: PanelIn, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    panel = Panel(**payload.model_dump())
    db.add(panel)
    db.commit()
    db.refresh(panel)
    return _panel_payload(panel, db)


@api.get("/panels/{panel_id}")
async def get_panel(panel_id: int, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    panel = db.get(Panel, panel_id)
    if panel is None:
        raise HTTPException(status_code=404, detail="Panel not found")
    return _panel_payload(panel, db)


@api.patch("/panels/{panel_id}")
async def update_panel(panel_id: int, payload: PanelPatch, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    panel = db.get(Panel, panel_id)
    if panel is None:
        raise HTTPException(status_code=404, detail="Panel not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(panel, key, value)
    db.commit()
    db.refresh(panel)
    return _panel_payload(panel, db)


@api.get("/panels/{panel_id}/snapshot")
async def get_panel_snapshot(panel_id: int, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    snapshot = db.execute(select(PanelSnapshot).where(PanelSnapshot.panel_id == panel_id)).scalar_one_or_none()
    semantic = db.execute(
        select(PanelSemanticSnapshot).where(PanelSemanticSnapshot.panel_id == panel_id)
    ).scalar_one_or_none()
    return {
        "snapshot": snapshot.data if snapshot else None,
        "snapshot_captured_at": snapshot.captured_at if snapshot else None,
        "semantic_snapshot": semantic.data if semantic else None,
        "semantic_captured_at": semantic.captured_at if semantic else None,
    }


@api.post("/panels/{panel_id}/test-qlik")
async def test_panel_qlik(
    panel_id: int,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    panel = db.get(Panel, panel_id)
    if panel is None or not panel.qlik_app_id:
        raise HTTPException(status_code=400, detail="Panel has no qlik_app_id")
    client = QlikEngineClient(settings)
    try:
        client.open_doc(panel.qlik_app_id)
        layout = client.get_layout()
        return {"status": "ok", "title": layout.get("qTitle") or layout.get("title"), "app_id": panel.qlik_app_id}
    except Exception as exc:
        logger.exception("Falha ao testar painel Qlik panel_id=%s", panel_id)
        raise HTTPException(
            status_code=502,
            detail="Não foi possível conectar ao Qlik. Verifique servidor, certificado e app id.",
        ) from exc
    finally:
        client.close()


@api.get("/panels/{panel_id}/fields")
def list_panel_fields(
    panel_id: int,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    panel = db.get(Panel, panel_id)
    if panel is None:
        raise HTTPException(status_code=404, detail="Painel não encontrado.")
    if not panel.qlik_app_id:
        raise HTTPException(status_code=400, detail="Informe o ID do aplicativo Qlik antes de listar campos.")

    client = QlikEngineClient(settings)
    try:
        client.open_doc(panel.qlik_app_id)
        fields = client.get_available_fields()
        return {"panel_id": panel.id, "app_id": panel.qlik_app_id, "fields": fields}
    except Exception as exc:
        logger.exception("Falha ao listar campos Qlik panel_id=%s", panel_id)
        raise HTTPException(
            status_code=502,
            detail="Não foi possível listar os campos do Qlik. Verifique a conexão e o ID do aplicativo.",
        ) from exc
    finally:
        client.close()


@api.get("/panels/{panel_id}/fields/{field_name}/values")
def list_panel_field_values(
    panel_id: int,
    field_name: str,
    limit: int = Query(default=200, ge=1, le=1000),
    search: str = Query(default="", max_length=200),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    panel = db.get(Panel, panel_id)
    if panel is None:
        raise HTTPException(status_code=404, detail="Painel não encontrado.")
    if not panel.qlik_app_id:
        raise HTTPException(status_code=400, detail="Informe o ID do aplicativo Qlik antes de buscar valores.")

    client = QlikEngineClient(settings)
    try:
        client.open_doc(panel.qlik_app_id)
        fields = client.get_available_fields()
        actual_field = next(
            (item["name"] for item in fields if str(item.get("name") or "").casefold() == field_name.casefold()),
            None,
        )
        if actual_field is None:
            raise HTTPException(status_code=404, detail=f"Campo não encontrado: {field_name}")
        client.clear_all()
        result = client.get_field_values(actual_field, limit=limit, search=search)
        return {"panel_id": panel.id, "search": search, **result}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Falha ao listar valores Qlik panel_id=%s field=%s", panel_id, field_name)
        raise HTTPException(
            status_code=502,
            detail=f"Não foi possível listar os valores do campo {field_name}.",
        ) from exc
    finally:
        client.close()


@api.post("/panels/{panel_id}/filters/test")
def test_panel_filters(
    panel_id: int,
    filter_config: dict[str, Any] = Body(...),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    panel = db.get(Panel, panel_id)
    if panel is None:
        raise HTTPException(status_code=404, detail="Painel não encontrado.")
    if not panel.qlik_app_id:
        raise HTTPException(status_code=400, detail="Informe o ID do aplicativo Qlik antes de validar filtros.")
    if not isinstance(filter_config.get("selections", []), list):
        raise HTTPException(status_code=400, detail="O campo selections deve ser uma lista JSON.")
    if not isinstance(filter_config.get("scenarios", []), list):
        raise HTTPException(status_code=400, detail="O campo scenarios deve ser uma lista JSON.")

    try:
        return diagnose_filters(
            engine_client=QlikEngineClient(settings),
            app_id=panel.qlik_app_id,
            filter_config=filter_config,
            objects=_active_object_config(db, panel.id),
        )
    except QlikSelectionError as exc:
        logger.warning("Filtro não permaneceu ativo no Qlik panel_id=%s error=%s", panel_id, exc)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Falha ao diagnosticar filtros Qlik panel_id=%s", panel_id)
        raise HTTPException(
            status_code=502,
            detail="Não foi possível validar os filtros no Qlik. Consulte os logs técnicos do serviço web.",
        ) from exc


@api.post("/panels/{panel_id}/send-email")
def send_panel_email(
    panel_id: int,
    send_request: ConfirmedSendRequest,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    panel = db.get(Panel, panel_id)
    if panel is None:
        raise HTTPException(status_code=404, detail="Painel nao encontrado.")
    if not panel.is_active:
        raise HTTPException(status_code=400, detail="Painel inativo nao pode ser disparado.")

    repo = Repo(db)
    min_level = PermissionLevel.from_string(
        panel.min_permission_level,
        default=settings.default_min_permission,
    )
    authorized_contacts = [
        contact
        for contact in repo.get_authorized_contacts(panel.id, min_level)
        if contact.get("email")
    ]
    if send_request.contact_id is not None:
        authorized_contacts = [
            contact
            for contact in authorized_contacts
            if contact.get("contact_id") == send_request.contact_id
        ]
    if not authorized_contacts:
        raise HTTPException(
            status_code=400,
            detail="Nenhum contato ativo com e-mail esta autorizado para este painel ou destinatario.",
        )

    filter_audit = _filter_audit_context(panel)
    duplicate_deliveries = _recent_equivalent_manual_deliveries(
        db,
        panel_id=panel.id,
        contact_ids=[int(contact["contact_id"]) for contact in authorized_contacts if contact.get("contact_id")],
        resolved_filter_config=filter_audit["resolved_filter_config"],
        window_minutes=settings.notification_dedup_window_minutes,
    )
    if duplicate_deliveries and not send_request.force:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "duplicate_manual_delivery",
                "message": (
                    "Já existe envio manual equivalente para pelo menos um destinatário "
                    f"nos últimos {settings.notification_dedup_window_minutes} minutos. "
                    "Cancele ou confirme novamente para forçar um novo envio."
                ),
                "window_minutes": settings.notification_dedup_window_minutes,
                "duplicate_recipients": len({item.contact_id for item in duplicate_deliveries}),
            },
        )
    forced_manual = bool(send_request.force and duplicate_deliveries)

    active_objects = db.execute(
        select(PanelObject)
        .where(PanelObject.panel_id == panel.id)
        .where(PanelObject.is_active.is_(True))
    ).scalars().all()
    if active_objects and not panel.qlik_app_id:
        raise HTTPException(
            status_code=400,
            detail="Este painel tem objetos cadastrados, mas nao possui Qlik App ID para leitura.",
        )

    semantic_snapshot = None
    semantic_diff = [f"Disparo manual de e-mail do painel {panel.name}."]
    previous_semantic = repo.get_semantic_snapshot(panel.id)
    if active_objects and panel.qlik_app_id:
        try:
            semantic_snapshot = capture_semantic_snapshot(panel.id, QlikEngineClient(settings))
        except QlikSelectionError as exc:
            logger.warning("Filtro não aplicado no disparo manual panel_id=%s error=%s", panel.id, exc)
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Falha ao capturar objetos para disparo manual panel_id=%s", panel.id)
            raise HTTPException(
                status_code=502,
                detail="Nao foi possivel ler os objetos do Qlik para montar o e-mail.",
            ) from exc
        if not _semantic_snapshot_has_values(semantic_snapshot):
            detail = "Filtro aplicado, mas nenhum objeto retornou dados para essa combinação."
            try:
                diagnostic = diagnose_filters(
                    engine_client=QlikEngineClient(settings),
                    app_id=panel.qlik_app_id,
                    filter_config=panel.filter_config or {},
                    objects=_active_object_config(db, panel.id),
                )
                detail = diagnostic.get("message") or detail
            except Exception:
                logger.exception("Falha no diagnóstico complementar de filtros panel_id=%s", panel.id)
            raise HTTPException(
                status_code=502,
                detail=detail,
            )
        semantic_diff = compute_semantic_diff(previous_semantic, semantic_snapshot) or semantic_diff
        repo.upsert_semantic_snapshot(panel.id, semantic_snapshot)
        db.commit()

    latest_hash = db.execute(select(PanelHash).where(PanelHash.panel_id == panel.id)).scalar_one_or_none()
    if semantic_snapshot is None:
        semantic = db.execute(
            select(PanelSemanticSnapshot).where(PanelSemanticSnapshot.panel_id == panel.id)
        ).scalar_one_or_none()
        semantic_snapshot = semantic.data if semantic else None
    sha256 = latest_hash.sha256 if latest_hash else "manual-email"
    payload = {
        "panel": {
            "id": panel.id,
            "name": panel.name,
            "file_name": panel.file_name,
            "hash": sha256,
        },
        "triggered_at": datetime.now(timezone.utc).isoformat(),
        "hash": sha256,
        "sha256": sha256,
        "previous_snapshot": None,
        "current_snapshot": {},
        "diff": {"added": [], "removed": [], "changed": []},
        "semantic_snapshot": semantic_snapshot,
        "semantic_diff": semantic_diff,
        "authorized_contacts": authorized_contacts,
        "notification_channel": "email",
        "instrucoes": "Gerar e-mail breve e executivo para disparo manual do painel selecionado.",
        "trigger_type": "manual",
        "bypass_dedup": forced_manual,
        "manual_force": forced_manual,
        **filter_audit,
    }

    service = WebhookNotificationService(settings)
    accepted = service.send_scheduled(
        {"id": panel.id, "name": panel.name, "file_name": panel.file_name, "hash": sha256},
        {"manual": "email"},
        payload=payload,
        context={"panel_id": panel.id, "panel_name": panel.name, "file_name": panel.file_name},
    )
    if accepted is False:
        raise HTTPException(status_code=502, detail="O webhook recusou o envio manual. Nenhum envio foi confirmado.")
    return {
        "status": "queued",
        "recipients": len(authorized_contacts),
        "objects": len(active_objects),
        "captured": bool(semantic_snapshot),
        "forced": forced_manual,
    }


@api.get("/qlik/apps")
async def list_qlik_apps(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    client = QlikEngineClient(settings)
    try:
        apps = client.get_app_list()
        return {"apps": apps.to_dict(orient="records")}
    except Exception as exc:
        logger.exception("Falha ao listar apps Qlik")
        raise HTTPException(
            status_code=502,
            detail="Não foi possível conectar ao Qlik. Verifique servidor e certificados.",
        ) from exc
    finally:
        client.close()


@api.get("/panels/{panel_id}/objects")
async def list_panel_objects(panel_id: int, db: Session = Depends(get_db_session)) -> list[dict[str, Any]]:
    objects = db.execute(
        select(PanelObject).where(PanelObject.panel_id == panel_id).order_by(PanelObject.position, PanelObject.name)
    ).scalars().all()
    return [
        _model_dict(
            item,
            ["id", "panel_id", "object_id", "object_type", "name", "position", "is_active", "last_read_at", "last_value", "created_at"],
        )
        for item in objects
    ]


@api.post("/panels/{panel_id}/objects")
async def create_panel_object(panel_id: int, payload: PanelObjectIn, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    if db.get(Panel, panel_id) is None:
        raise HTTPException(status_code=404, detail="Panel not found")
    record = PanelObject(panel_id=panel_id, **payload.model_dump())
    db.add(record)
    db.commit()
    db.refresh(record)
    return _model_dict(record, ["id", "panel_id", "object_id", "object_type", "name", "position", "is_active", "created_at"])


@api.patch("/panels/{panel_id}/objects/{object_pk}")
async def update_panel_object(
    panel_id: int,
    object_pk: int,
    payload: PanelObjectPatch,
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    record = db.get(PanelObject, object_pk)
    if record is None or record.panel_id != panel_id:
        raise HTTPException(status_code=404, detail="Object not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(record, key, value)
    db.commit()
    db.refresh(record)
    return _model_dict(record, ["id", "panel_id", "object_id", "object_type", "name", "position", "is_active", "last_read_at", "last_value"])


@api.delete("/panels/{panel_id}/objects/{object_pk}")
async def delete_panel_object(panel_id: int, object_pk: int, db: Session = Depends(get_db_session)) -> dict[str, str]:
    record = db.get(PanelObject, object_pk)
    if record is None or record.panel_id != panel_id:
        raise HTTPException(status_code=404, detail="Object not found")
    db.delete(record)
    db.commit()
    return {"status": "deleted"}


@api.post("/panels/{panel_id}/objects/discover")
async def discover_panel_objects(
    panel_id: int,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    panel = db.get(Panel, panel_id)
    if panel is None or not panel.qlik_app_id:
        raise HTTPException(status_code=400, detail="Panel has no qlik_app_id")
    client = QlikEngineClient(settings)
    try:
        objects = client.list_kpi_objects(panel.qlik_app_id)
        if not objects:
            raise HTTPException(
                status_code=404,
                detail="O app foi encontrado, mas nenhum KPI/objeto compatível foi retornado.",
            )
        return {"objects": objects}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Falha ao descobrir objetos Qlik panel_id=%s", panel_id)
        raise HTTPException(
            status_code=502,
            detail="Não foi possível conectar ao Qlik. Verifique servidor, certificado e app id.",
        ) from exc
    finally:
        client.close()


@api.post("/panels/{panel_id}/objects/{object_pk}/test-read")
async def test_read_panel_object(
    panel_id: int,
    object_pk: int,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    panel = db.get(Panel, panel_id)
    record = db.get(PanelObject, object_pk)
    if panel is None or record is None or record.panel_id != panel_id or not panel.qlik_app_id:
        raise HTTPException(status_code=404, detail="Panel/object not found")
    client = QlikEngineClient(settings)
    try:
        client.open_doc(panel.qlik_app_id)
        client.clear_all()
        selections = resolve_dynamic_filter_tokens((panel.filter_config or {}).get("selections") or [])
        final_active_selections = (
            client.apply_selections(selections, validate_activation=True) if selections else []
        )
        object_type = (record.object_type or "").lower()
        value = client.get_kpi_value(record.object_id) if object_type == "kpi" else client.get_hypercube_data(record.object_id)
        record.last_read_at = datetime.now(timezone.utc)
        record.last_value = value if isinstance(value, dict) else {"value": value}
        db.commit()
        return {
            "status": "ok",
            "value": value,
            "last_read_at": record.last_read_at,
            "object_type": record.object_type,
            "final_active_selections": final_active_selections,
            "message": "Leitura realizada com sucesso." if value else "Objeto lido, mas nenhum valor foi retornado.",
        }
    except QlikSelectionError as exc:
        logger.warning(
            "Filtro não aplicado no teste de objeto panel_id=%s object_id=%s error=%s",
            panel_id,
            record.object_id,
            exc,
        )
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Falha ao ler objeto Qlik panel_id=%s object_id=%s", panel_id, record.object_id)
        raise HTTPException(
            status_code=502,
            detail="O objeto não pôde ser lido. Verifique se o ID ainda existe no painel.",
        ) from exc
    finally:
        client.close()


@api.get("/contacts")
async def list_contacts(db: Session = Depends(get_db_session)) -> list[dict[str, Any]]:
    contacts = db.execute(select(Contact).order_by(Contact.name, Contact.email, Contact.phone_e164)).scalars().all()
    return [_contact_payload(item) for item in contacts]


@api.post("/contacts")
async def create_contact(payload: ContactIn, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    contact = Contact(**payload.model_dump())
    _validate_contact_state(contact)
    db.add(contact)
    db.commit()
    db.refresh(contact)
    return _contact_payload(contact)


@api.patch("/contacts/{contact_id}")
async def update_contact(contact_id: int, payload: ContactPatch, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    contact = db.get(Contact, contact_id)
    if contact is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(contact, key, value)
    _validate_contact_state(contact)
    db.commit()
    db.refresh(contact)
    return _contact_payload(contact)


@api.post("/contacts/{contact_id}/test-send")
async def test_contact_send(
    contact_id: int,
    send_request: ConfirmedSendRequest,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    contact = db.get(Contact, contact_id)
    if contact is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    service = WebhookNotificationService(settings)
    payload = {
        "panel": {"id": 0, "name": "Teste administrativo", "file_name": "admin", "hash": "test"},
        "triggered_at": datetime.now(timezone.utc).isoformat(),
        "hash": "test",
        "sha256": "test",
        "diff": {"added": [], "removed": [], "changed": []},
        "semantic_diff": ["Mensagem de teste enviada pela interface administrativa."],
        "trigger_type": "test",
        "bypass_dedup": True,
        "filter_config": {},
        "resolved_filter_config": {},
        "applied_selections": [],
        "authorized_contacts": [
            {
                "contact_id": contact.id,
                "phone_e164": contact.phone_e164,
                "email": contact.email,
                "preferred_channel": contact.preferred_channel,
                "permission_level": "admin",
            }
        ],
    }
    service.send_on_change({"id": 0, "name": "Teste administrativo", "file_name": "admin", "hash": "test"}, {}, payload=payload)
    return {"status": "queued"}


@api.get("/panels/{panel_id}/permissions")
async def list_permissions(panel_id: int, db: Session = Depends(get_db_session)) -> list[dict[str, Any]]:
    permissions = db.execute(
        select(ContactPanelPermission).where(ContactPanelPermission.panel_id == panel_id).order_by(ContactPanelPermission.id)
    ).scalars().all()
    return [_permission_payload(item) for item in permissions]


@api.post("/panels/{panel_id}/permissions")
async def create_permission(panel_id: int, payload: PermissionIn, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    if db.get(Panel, panel_id) is None or db.get(Contact, payload.contact_id) is None:
        raise HTTPException(status_code=404, detail="Panel/contact not found")
    existing = db.execute(
        select(ContactPanelPermission).where(
            and_(
                ContactPanelPermission.panel_id == panel_id,
                ContactPanelPermission.contact_id == payload.contact_id,
            )
        )
    ).scalar_one_or_none()
    if existing:
        existing.permission_level = payload.permission_level
        existing.summary_mode = payload.summary_mode
        existing.is_active = payload.is_active
        record = existing
    else:
        record = ContactPanelPermission(panel_id=panel_id, **payload.model_dump())
        db.add(record)
    db.commit()
    db.refresh(record)
    return _permission_payload(record)


@api.patch("/permissions/{permission_id}")
async def update_permission(permission_id: int, payload: PermissionPatch, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    permission = db.get(ContactPanelPermission, permission_id)
    if permission is None:
        raise HTTPException(status_code=404, detail="Permission not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(permission, key, value)
    db.commit()
    db.refresh(permission)
    return _permission_payload(permission)


@api.delete("/permissions/{permission_id}")
async def delete_permission(permission_id: int, db: Session = Depends(get_db_session)) -> dict[str, str]:
    permission = db.get(ContactPanelPermission, permission_id)
    if permission is None:
        raise HTTPException(status_code=404, detail="Permission not found")
    db.delete(permission)
    db.commit()
    return {"status": "deleted"}


@api.get("/notification-rules")
async def list_notification_rules(db: Session = Depends(get_db_session)) -> list[dict[str, Any]]:
    rules = db.execute(select(PanelNotificationRule).order_by(PanelNotificationRule.panel_id)).scalars().all()
    return [_rule_payload(item, db) for item in rules]


@api.post("/notification-rules")
async def create_notification_rule(payload: NotificationRuleIn, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    _validate_rule_payload(db, payload)
    record = db.get(PanelNotificationRule, payload.panel_id)
    if record is None:
        record = PanelNotificationRule(**payload.model_dump())
        db.add(record)
    else:
        for key, value in payload.model_dump().items():
            setattr(record, key, value)
    db.commit()
    db.refresh(record)
    return _rule_payload(record, db)


@api.patch("/notification-rules/{panel_id}")
async def update_notification_rule(
    panel_id: int,
    payload: NotificationRulePatch,
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    rule = db.get(PanelNotificationRule, panel_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Rule not found")
    _validate_rule_payload(db, payload, panel_id=panel_id)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(rule, key, value)
    db.commit()
    db.refresh(rule)
    return _rule_payload(rule, db)


@api.post("/notification-rules/{panel_id}/test")
async def test_notification_rule(
    panel_id: int,
    send_request: ConfirmedSendRequest,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db_session),
) -> dict[str, str]:
    panel = db.get(Panel, panel_id)
    if panel is None:
        raise HTTPException(status_code=404, detail="Panel not found")
    rule = db.get(PanelNotificationRule, panel_id)
    contacts = db.execute(
        select(Contact)
        .join(ContactPanelPermission, Contact.id == ContactPanelPermission.contact_id)
        .where(ContactPanelPermission.panel_id == panel_id)
        .where(ContactPanelPermission.is_active.is_(True))
        .where(Contact.is_active.is_(True))
    ).scalars().all()
    if send_request.contact_id is not None:
        contacts = [item for item in contacts if item.id == send_request.contact_id]
    if not contacts:
        raise HTTPException(status_code=400, detail="Nenhum destinatario ativo foi selecionado para o teste.")
    service = WebhookNotificationService(settings)
    payload = {
        "panel": {"id": panel.id, "name": panel.name, "file_name": panel.file_name, "hash": "test"},
        "triggered_at": datetime.now(timezone.utc).isoformat(),
        "hash": "test",
        "sha256": "test",
        "diff": {"added": [], "removed": [], "changed": []},
        "semantic_diff": ["Teste manual de regra de notificacao."],
        "trigger_type": "test",
        "bypass_dedup": True,
        **_filter_audit_context(panel),
        "notification_channel": getattr(rule, "channel", None),
        "rule_object_id": getattr(rule, "object_id", None),
        "authorized_contacts": [
            {
                "contact_id": item.id,
                "phone_e164": item.phone_e164,
                "email": item.email,
                "preferred_channel": item.preferred_channel,
                "permission_level": "admin",
            }
            for item in contacts
        ],
    }
    service.send_on_change({"id": panel.id, "name": panel.name, "file_name": panel.file_name, "hash": "test"}, {}, payload=payload)
    return {"status": "queued"}


@api.get("/notifications")
async def list_notifications(
    panel_id: Optional[int] = None,
    contact_id: Optional[int] = None,
    status_value: Optional[str] = Query(default=None, alias="status"),
    channel: Optional[str] = None,
    trigger_type: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    db: Session = Depends(get_db_session),
) -> list[dict[str, Any]]:
    stmt = select(NotificationDelivery)
    conditions = []
    if panel_id is not None:
        conditions.append(NotificationDelivery.panel_id == panel_id)
    if contact_id is not None:
        conditions.append(NotificationDelivery.contact_id == contact_id)
    if status_value:
        conditions.append(NotificationDelivery.status == status_value)
    if channel:
        conditions.append(NotificationDelivery.channel == channel)
    if trigger_type:
        conditions.append(NotificationDelivery.trigger_type == trigger_type)
    if date_from:
        try:
            conditions.append(NotificationDelivery.created_at >= datetime.fromisoformat(date_from))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Data inicial inválida.") from exc
    if date_to:
        try:
            end_dt = datetime.fromisoformat(date_to).replace(hour=23, minute=59, second=59)
            conditions.append(NotificationDelivery.created_at <= end_dt)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Data final inválida.") from exc
    if conditions:
        stmt = stmt.where(and_(*conditions))
    deliveries = db.execute(stmt.order_by(desc(NotificationDelivery.created_at)).limit(100)).scalars().all()
    return [_delivery_payload(item) for item in deliveries]


@api.get("/notifications/{delivery_id}")
async def get_notification(delivery_id: int, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    delivery = db.get(NotificationDelivery, delivery_id)
    if delivery is None:
        raise HTTPException(status_code=404, detail="Notification not found")
    return _delivery_payload(delivery)


@api.get("/contacts/{contact_id}/panels")
async def list_contact_panels(contact_id: int, db: Session = Depends(get_db_session)) -> list[dict[str, Any]]:
    rows = db.execute(
        select(ContactPanelPermission, Panel)
        .join(Panel, ContactPanelPermission.panel_id == Panel.id)
        .where(ContactPanelPermission.contact_id == contact_id)
    ).all()
    return [{"permission": _permission_payload(permission), "panel": _panel_payload(panel, db)} for permission, panel in rows]


router.include_router(public_api)
router.include_router(api)
