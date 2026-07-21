from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from api.admin import create_contact, create_permission, send_panel_email
from api.admin_schemas import ConfirmedSendRequest, ContactIn, PermissionIn
from api.webhook import ContactInfo, WebhookPayload, _claim_automatic_delivery, enviar
from configs.settings import PermissionLevel, load_settings
from qlik.scheduler import run_scheduled_notifications
from qlik.notification_service import WebhookNotificationService
from utils.database import (
    Contact,
    ContactPanelPermission,
    NotificationDelivery,
    Panel,
    PanelNotificationRule,
    get_session,
)


class FakeNotificationService:
    def __init__(self) -> None:
        self.scheduled_calls: list[dict] = []

    def send_scheduled(self, panel, rule, *, payload=None, context=None):
        self.scheduled_calls.append({"panel": panel, "rule": rule, "payload": payload})
        return True


def _panel_contact_rule(*, panel_paused: bool = False, rule_paused: bool = False):
    session = get_session()
    panel = Panel(
        name="Painel seguro",
        file_name=f"safe-{datetime.now(timezone.utc).timestamp()}.qvf",
        notifications_paused=panel_paused,
    )
    contact = Contact(
        name="Destinatário",
        email=f"safe-{datetime.now(timezone.utc).timestamp()}@example.com",
        preferred_channel="email",
    )
    session.add_all([panel, contact])
    session.flush()
    session.add(
        ContactPanelPermission(
            panel_id=panel.id,
            contact_id=contact.id,
            permission_level=PermissionLevel.NIVEL3.value,
        )
    )
    rule = PanelNotificationRule(
        panel_id=panel.id,
        frequency="daily",
        notifications_paused=rule_paused,
    )
    session.add(rule)
    session.commit()
    return session, panel, contact, rule


def test_creating_contact_does_not_send_notification(test_env, monkeypatch):
    class ForbiddenService:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("Cadastro de contato não pode criar serviço de notificação")

    monkeypatch.setattr("api.admin.WebhookNotificationService", ForbiddenService)
    session = get_session()
    result = asyncio.run(
        create_contact(
            ContactIn(name="Novo contato", email="novo@example.com", preferred_channel="email"),
            db=session,
        )
    )
    assert result["email"] == "novo@example.com"
    assert session.query(Contact).count() == 1


def test_linking_contact_to_panel_does_not_send_notification(test_env, monkeypatch):
    class ForbiddenService:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("Vínculo de recebimento não pode enviar notificação")

    monkeypatch.setattr("api.admin.WebhookNotificationService", ForbiddenService)
    session = get_session()
    panel = Panel(name="Painel", file_name="permission.qvf")
    contact = Contact(email="permission@example.com", preferred_channel="email")
    session.add_all([panel, contact])
    session.commit()

    result = asyncio.run(
        create_permission(
            panel.id,
            PermissionIn(contact_id=contact.id, permission_level="nivel3"),
            db=session,
        )
    )
    assert result["contact_id"] == contact.id
    assert session.query(ContactPanelPermission).count() == 1


def test_dedup_claim_blocks_equivalent_delivery_inside_window(test_env):
    settings = load_settings()
    session, panel, contact, _rule = _panel_contact_rule()
    recipient = ContactInfo(contact_id=contact.id, email=contact.email, preferred_channel="email")

    first_allowed, first_id = _claim_automatic_delivery(
        panel_id=panel.id,
        contact=recipient,
        channel="email",
        rule_panel_id=panel.id,
        reference_period="daily:2026-07-20",
        settings=settings,
        bypass_dedup=False,
    )
    second_allowed, second_id = _claim_automatic_delivery(
        panel_id=panel.id,
        contact=recipient,
        channel="email",
        rule_panel_id=panel.id,
        reference_period="daily:2026-07-20",
        settings=settings,
        bypass_dedup=False,
    )

    assert (first_allowed, first_id is not None) == (True, True)
    assert (second_allowed, second_id) == (False, None)
    session.close()


def test_webhook_dedup_does_not_call_email_provider_twice(test_env, monkeypatch):
    settings = load_settings()
    session, panel, contact, _rule = _panel_contact_rule()
    provider_calls: list[str] = []

    async def fake_send_email(to_email, subject, body_html, context, settings):
        provider_calls.append(to_email)
        return {"status": "ok", "attempts": 1}

    monkeypatch.setattr("api.webhook.send_email_notification", fake_send_email)
    payload = WebhookPayload(
        panel={"id": panel.id, "name": panel.name, "file_name": panel.file_name, "hash": "same"},
        triggered_at="2026-07-20T18:00:00Z",
        hash="same",
        sha256="same",
        diff={},
        authorized_contacts=[
            {
                "contact_id": contact.id,
                "email": contact.email,
                "preferred_channel": "email",
            }
        ],
        notification_channel="email",
        notification_rule_id=panel.id,
        reference_period="daily:2026-07-20",
        trigger_type="scheduled",
        filter_config={"selections": [{"field": "Ano", "values": ["**CURRENT_YEAR**"]}]},
        resolved_filter_config={"selections": [{"field": "Ano", "values": ["2026"]}]},
        applied_selections=[{"field": "Ano", "values": ["2026"]}],
    )

    first = asyncio.run(enviar(payload=payload, _=None, settings=settings))
    second = asyncio.run(enviar(payload=payload, _=None, settings=settings))

    assert len(provider_calls) == 1
    assert first["deliveries"][0]["results"]["email"]["status"] == "ok"
    assert second["deliveries"][0]["results"]["email"]["status"] == "deduplicated"
    deliveries = session.query(NotificationDelivery).order_by(NotificationDelivery.id).all()
    assert [item.status for item in deliveries] == ["sent", "deduplicated"]
    assert deliveries[0].trigger_type == "scheduled"
    assert deliveries[0].resolved_filter_config["selections"][0]["values"] == ["2026"]
    assert deliveries[1].dedup_reason == "recent_equivalent_delivery"
    session.close()


def test_daily_scheduler_does_not_send_twice_same_day(test_env):
    settings = load_settings()
    session, _panel, _contact, rule = _panel_contact_rule()
    service = FakeNotificationService()

    run_scheduled_notifications(settings, session_factory=get_session, notification_service=service)
    run_scheduled_notifications(settings, session_factory=get_session, notification_service=service)

    session.refresh(rule)
    assert len(service.scheduled_calls) == 1
    assert rule.last_sent_at is not None
    assert service.scheduled_calls[0]["payload"]["trigger_type"] == "scheduled"


@pytest.mark.parametrize(
    ("panel_paused", "rule_paused"),
    [(True, False), (False, True)],
)
def test_paused_panel_or_rule_is_not_sent(test_env, panel_paused, rule_paused):
    settings = load_settings()
    session, _panel, _contact, rule = _panel_contact_rule(
        panel_paused=panel_paused,
        rule_paused=rule_paused,
    )
    service = FakeNotificationService()

    run_scheduled_notifications(settings, session_factory=get_session, notification_service=service)

    session.refresh(rule)
    assert service.scheduled_calls == []
    assert rule.last_sent_at is None
    assert rule.last_checked_at is not None


def test_manual_send_requires_confirmation_and_can_target_one_contact(test_env, monkeypatch):
    settings = load_settings()
    session, panel, contact, _rule = _panel_contact_rule(panel_paused=True)
    service = FakeNotificationService()
    monkeypatch.setattr("api.admin.WebhookNotificationService", lambda _settings: service)

    with pytest.raises(ValidationError):
        ConfirmedSendRequest(confirmed=False)

    result = send_panel_email(
        panel.id,
        ConfirmedSendRequest(confirmed=True, contact_id=contact.id),
        settings=settings,
        db=session,
    )

    assert result["recipients"] == 1
    assert len(service.scheduled_calls) == 1
    payload = service.scheduled_calls[0]["payload"]
    assert payload["bypass_dedup"] is False
    assert payload["manual_force"] is False
    assert payload["authorized_contacts"][0]["contact_id"] == contact.id


def test_manual_duplicate_requires_explicit_force(test_env, monkeypatch):
    settings = load_settings()
    session, panel, contact, _rule = _panel_contact_rule(panel_paused=True)
    session.add(
        NotificationDelivery(
            panel_id=panel.id,
            contact_id=contact.id,
            channel="email",
            status="sent",
            trigger_type="manual",
            resolved_filter_config={},
        )
    )
    session.commit()
    service = FakeNotificationService()
    monkeypatch.setattr("api.admin.WebhookNotificationService", lambda _settings: service)

    with pytest.raises(HTTPException) as exc_info:
        send_panel_email(
            panel.id,
            ConfirmedSendRequest(confirmed=True, contact_id=contact.id),
            settings=settings,
            db=session,
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["code"] == "duplicate_manual_delivery"
    assert service.scheduled_calls == []

    result = send_panel_email(
        panel.id,
        ConfirmedSendRequest(confirmed=True, contact_id=contact.id, force=True),
        settings=settings,
        db=session,
    )
    payload = service.scheduled_calls[0]["payload"]
    assert result["forced"] is True
    assert payload["bypass_dedup"] is True
    assert payload["manual_force"] is True


def test_forced_manual_delivery_is_audited(test_env, monkeypatch):
    settings = load_settings()
    session, panel, contact, _rule = _panel_contact_rule()

    async def fake_send_email(*_args, **_kwargs):
        return {"status": "ok", "attempts": 1}

    monkeypatch.setattr("api.webhook.send_email_notification", fake_send_email)
    payload = WebhookPayload(
        panel={"id": panel.id, "name": panel.name, "file_name": panel.file_name, "hash": "manual"},
        triggered_at="2026-07-21T18:00:00Z",
        hash="manual",
        sha256="manual",
        diff={},
        authorized_contacts=[{"contact_id": contact.id, "email": contact.email, "preferred_channel": "email"}],
        notification_channel="email",
        trigger_type="manual",
        bypass_dedup=True,
        manual_force=True,
        resolved_filter_config={"selections": []},
    )

    asyncio.run(enviar(payload=payload, _=None, settings=settings))

    delivery = session.query(NotificationDelivery).one()
    assert delivery.status == "sent"
    assert delivery.dedup_reason == "manual_forced"


def test_webhook_provider_error_is_not_reported_as_success(test_env, monkeypatch):
    settings = load_settings()

    class FakeResponse:
        status_code = 200

        def json(self):
            return {
                "status": "completed",
                "deliveries": [
                    {
                        "results": {
                            "email": {"status": "error", "error": "smtp_unavailable"},
                        }
                    }
                ],
            }

    monkeypatch.setattr("qlik.notification_service._post_with_retry", lambda *_args, **_kwargs: FakeResponse())

    service = WebhookNotificationService(settings)
    assert service.send_scheduled({}, {}, payload={"panel": {"id": 1}}) is False
