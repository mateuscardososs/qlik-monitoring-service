from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid  # para gerar valores únicos em cada teste

import pytest

from src.configs.settings import PermissionLevel, load_settings
from src.qlik.qlik_client import CheckResult
from src.qlik.scheduler import _is_cron_due, _is_rule_due, run_scheduled_notifications
from src.qlik.scanner import _process_result
from src.qlik.notification_service import NotificationService
from src.utils.database import (
    Contact,
    ContactPanelPermission,
    Panel,
    PanelNotificationRule,
    get_session,
    init_engine,
    create_all,
)


class FakeNotificationService:
    def __init__(self) -> None:
        self.on_change_calls: list[dict] = []
        self.scheduled_calls: list[dict] = []
        self.test_calls: list[str] = []

    def send_on_change(self, panel, diff, *, payload=None, context=None) -> None:  # type: ignore[override]
        self.on_change_calls.append(
            {"panel": panel, "diff": diff, "payload": payload, "context": context}
        )

    def send_scheduled(self, panel, rule, *, payload=None, context=None) -> None:  # type: ignore[override]
        self.scheduled_calls.append(
            {"panel": panel, "rule": rule, "payload": payload, "context": context}
        )

    def send_test(self, message: str) -> None:
        self.test_calls.append(message)


def _setup_inmemory_db() -> None:
    """
    Inicializa um banco SQLite em memória só para os testes deste módulo.
    Assim não encostamos no PostgreSQL real.
    """
    init_engine("sqlite:///:memory:")
    create_all()


def _make_panel_with_contact(session) -> tuple[Panel, Contact]:
    # file_name único para não bater no UNIQUE(panels.file_name)
    unique_suffix = uuid.uuid4().hex
    panel = Panel(
        name="Painel Teste",
        file_name=f"teste_{unique_suffix}.qvf",
    )

    # email único para não bater no UNIQUE(contacts.email)
    unique_email = f"teste+{unique_suffix}@example.com"

    contact = Contact(email=unique_email)
    session.add_all([panel, contact])
    session.flush()

    permission = ContactPanelPermission(
        contact_id=contact.id,
        panel_id=panel.id,
        permission_level=PermissionLevel.NIVEL3.value,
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


def test_is_rule_due_respects_interval_seconds():
    now = datetime.now(timezone.utc)
    rule = PanelNotificationRule(
        panel_id=1,
        frequency="daily",
        interval_seconds=120,
        last_sent_at=None,
    )
    assert _is_rule_due(rule, now) is True

    rule.last_sent_at = now - timedelta(seconds=30)
    assert _is_rule_due(rule, now) is False

    rule.last_sent_at = now - timedelta(seconds=150)
    assert _is_rule_due(rule, now) is True


def test_cron_due_only_inside_current_poll_window():
    panel = Panel(name="PMO", file_name="PMO.qvf", schedule_cron="0 8 * * *")

    assert _is_cron_due(
        panel,
        datetime(2026, 7, 21, 8, 0, 9, tzinfo=timezone.utc),
        poll_interval_seconds=10,
    ) is True
    assert _is_cron_due(
        panel,
        datetime(2026, 7, 21, 17, 15, tzinfo=timezone.utc),
        poll_interval_seconds=10,
    ) is False


def test_cron_due_does_not_repeat_after_current_slot_was_sent():
    panel = Panel(
        name="PMO",
        file_name="PMO.qvf",
        schedule_cron="0 8 * * *",
        last_scheduled_notification_at=datetime(2026, 7, 21, 8, 0, 5, tzinfo=timezone.utc),
    )

    assert _is_cron_due(
        panel,
        datetime(2026, 7, 21, 8, 0, 9, tzinfo=timezone.utc),
        poll_interval_seconds=10,
    ) is False

def test_scheduled_daily_triggers_webhook(test_env):
    settings = load_settings()
    _setup_inmemory_db()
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


def test_scheduler_captures_fresh_semantic_snapshot_before_sending(test_env, monkeypatch):
    settings = load_settings()
    _setup_inmemory_db()
    session = get_session()
    panel, _ = _make_panel_with_contact(session)
    panel.qlik_app_id = "app-pmo"
    rule = PanelNotificationRule(panel_id=panel.id, frequency="daily", last_sent_at=None)
    session.add(rule)
    session.commit()

    captured = {
        "baseline": {
            "Horas": {"type": "kpi", "value": {"qText": "12", "qNum": 12}},
        }
    }
    monkeypatch.setattr("src.qlik.scheduler.QlikEngineClient", lambda _settings: object())
    monkeypatch.setattr("src.qlik.scheduler._is_rule_due", lambda candidate, _now: candidate.panel_id == panel.id)
    monkeypatch.setattr(
        "src.qlik.scheduler.capture_semantic_snapshot",
        lambda panel_id, _client: captured if panel_id == panel.id else {},
    )
    fake_service = FakeNotificationService()

    run_scheduled_notifications(
        settings=settings,
        session_factory=get_session,
        engine_client=None,
        notification_service=fake_service,
    )

    assert len(fake_service.scheduled_calls) == 1
    assert fake_service.scheduled_calls[0]["payload"]["semantic_snapshot"] == captured


def test_scheduled_recent_daily_does_not_trigger(test_env):
    settings = load_settings()
    _setup_inmemory_db()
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
    _setup_inmemory_db()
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
        diff={
            "added": [],
            "removed": [],
            "changed": [{"filename": "f.qvf", "before": {}, "after": {}}],
        },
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
