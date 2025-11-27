from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from configs.settings import PermissionLevel, load_settings
from qlik.qlik_client import CheckResult
from qlik.scheduler import _is_rule_due, run_scheduled_notifications
from qlik.scanner import _process_result
from qlik.notification_service import NotificationService
from utils.database import (
    Contact,
    ContactPanelPermission,
    Panel,
    PanelNotificationRule,
    get_session,
)


class FakeNotificationService:
    def __init__(self) -> None:
        self.on_change_calls: list[dict] = []
        self.scheduled_calls: list[dict] = []
        self.test_calls: list[str] = []

    def send_on_change(self, panel, diff, *, payload=None, context=None) -> None:  # type: ignore[override]
        self.on_change_calls.append({"panel": panel, "diff": diff, "payload": payload, "context": context})

    def send_scheduled(self, panel, rule, *, payload=None, context=None) -> None:  # type: ignore[override]
        self.scheduled_calls.append({"panel": panel, "rule": rule, "payload": payload, "context": context})

    def send_test(self, message: str) -> None:
        self.test_calls.append(message)


def _make_panel_with_contact(session) -> tuple[Panel, Contact]:
    panel = Panel(name="Painel Teste", file_name="teste.qvf")
    contact = Contact(email="teste@example.com")
    session.add_all([panel, contact])
    session.flush()
    permission = ContactPanelPermission(
        contact_id=contact.id, panel_id=panel.id, permission_level=PermissionLevel.NIVEL3.value
    )
    session.add(permission)
    session.commit()
    return panel, contact


def test_is_rule_due_respects_frequency_and_last_sent(monkeypatch):
    now = datetime.now(timezone.utc)
    rule = PanelNotificationRule(panel_id=1, frequency="daily", last_sent_at=None)
    assert _is_rule_due(rule, now) is True

    rule.last_sent_at = now - timedelta(hours=23)
    assert _is_rule_due(rule, now) is False

    rule.last_sent_at = now - timedelta(days=2)
    assert _is_rule_due(rule, now) is True

    rule.frequency = "on_change_only"
    assert _is_rule_due(rule, now) is False

    rule.frequency = "unknown"
    assert _is_rule_due(rule, now) is False


def test_scheduled_daily_triggers_webhook(test_env):
    settings = load_settings()
    session = get_session()
    panel, _ = _make_panel_with_contact(session)
    rule = PanelNotificationRule(panel_id=panel.id, frequency="daily", last_sent_at=None)
    session.add(rule)
    session.commit()

    fake_service = FakeNotificationService()
    run_scheduled_notifications(
        settings=settings,
        session_factory=get_session,
        engine_client=None,
        notification_service=fake_service,
    )

    session.refresh(rule)
    refreshed_rule = rule
    assert len(fake_service.scheduled_calls) == 1
    assert refreshed_rule.last_sent_at is not None


def test_scheduled_recent_daily_does_not_trigger(test_env):
    settings = load_settings()
    session = get_session()
    panel, _ = _make_panel_with_contact(session)
    rule = PanelNotificationRule(
        panel_id=panel.id,
        frequency="daily",
        last_sent_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    session.add(rule)
    session.commit()

    fake_service = FakeNotificationService()

    run_scheduled_notifications(
        settings=settings,
        session_factory=get_session,
        engine_client=None,
        notification_service=fake_service,
    )
    assert fake_service.scheduled_calls == []


def test_process_result_calls_webhook_on_change(test_env):
    settings = load_settings()
    session = get_session()
    panel, _ = _make_panel_with_contact(session)

    fake_service = FakeNotificationService()

    result = CheckResult(
        panel_id=panel.id,
        panel_name=panel.name,
        file_name=panel.file_name,
        sha256="abc123",
        previous_snapshot={},
        current_snapshot={"manifest": []},
        diff={"added": [], "removed": [], "changed": [{"filename": "f.qvf", "before": {}, "after": {}}]},
        first_run=False,
        skip_notification=False,
    )

    _process_result(
        result,
        settings=settings,
        session_factory=get_session,
        engine_client=None,
        notification_service=fake_service,
    )
    assert len(fake_service.on_change_calls) == 1
