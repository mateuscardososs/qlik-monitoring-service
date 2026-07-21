from __future__ import annotations

from datetime import datetime, timedelta, timezone

from qlik.watch import _should_notify
from qlik.qlik_client import CheckResult


class DummyRule:
    def __init__(self, send_if_no_change: bool = False):
        self.send_if_no_change = send_if_no_change
        self.last_sent_at = None
        self.interval_seconds = 0


def _base_result(skip_notification: bool) -> CheckResult:
    return CheckResult(
        panel_id=1,
        panel_name="Panel",
        file_name=None,
        sha256="abc",
        previous_snapshot={},
        current_snapshot={},
        diff={"added": [], "removed": [], "changed": []},
        first_run=False,
        skip_notification=skip_notification,
        qlik_app_id="app",
    )


def test_should_notify_when_diff_exists():
    result = _base_result(skip_notification=False)
    rule = DummyRule(send_if_no_change=False)
    assert _should_notify(result, rule) is True


def test_should_skip_when_no_diff_and_rule_default():
    result = _base_result(skip_notification=True)
    rule = DummyRule(send_if_no_change=False)
    assert _should_notify(result, rule) is False


def test_should_send_when_no_diff_and_rule_forces_send():
    result = _base_result(skip_notification=True)
    rule = DummyRule(send_if_no_change=True)
    assert _should_notify(result, rule) is True


def test_process_once_reaches_engine_even_when_interval_blocks_notification(test_env, monkeypatch):
    from configs.settings import load_settings
    from qlik.watch import process_once

    settings = load_settings()

    class FakeRule:
        def __init__(self) -> None:
            self.send_if_no_change = False
            self.last_sent_at = datetime.now(timezone.utc)
            self.interval_seconds = 3600
            self.frequency = "on_change_only"
            self.notifications_paused = False
            self.last_checked_at = None

    class FakePanel:
        id = 1
        name = "Panel"
        file_name = "Panel.qvf"
        qlik_app_id = "app-123"
        min_permission_level = None
        notifications_paused = False
        schedule_cron = None

    class FakeRepo:
        def __init__(self) -> None:
            self.rule = FakeRule()
            self.panel = FakePanel()
            self.session = self
            self.semantic_reads: list[int] = []
            self.semantic_writes: list[tuple[int, dict]] = []
            self.added = []

        def get_notification_rules(self):
            return [(self.rule, self.panel)]

        def get_semantic_snapshot(self, panel_id):
            self.semantic_reads.append(panel_id)
            return None

        def upsert_semantic_snapshot(self, panel_id, data):
            self.semantic_writes.append((panel_id, data))

        def add(self, value):
            self.added.append(value)

        def commit(self):
            return None

        def rollback(self):
            return None

        def close(self):
            return None

    class FakeEngine:
        instances = []

        def __init__(self, settings):
            self.closed = False
            self.list_calls = []
            FakeEngine.instances.append(self)

        def list_kpi_objects(self, app_id):
            self.list_calls.append(app_id)
            return []

        def close(self):
            self.closed = True

    class FakeService:
        def __init__(self) -> None:
            self.calls = []

        def send_on_change(self, panel, diff, *, payload=None, context=None) -> None:
            self.calls.append({"panel": panel, "diff": diff, "payload": payload, "context": context})

    repo = FakeRepo()
    service = FakeService()
    semantic_calls = []

    monkeypatch.setattr("qlik.watch.Repo", lambda: repo)
    monkeypatch.setattr(
        "qlik.watch.get_notification_control",
        lambda _session: type("Control", (), {"notifications_paused": False})(),
    )
    monkeypatch.setattr("qlik.watch.automatic_pause_reason", lambda *args, **kwargs: None)
    monkeypatch.setattr("qlik.watch.QlikEngineClient", FakeEngine)
    monkeypatch.setattr(
        "qlik.watch.capture_semantic_snapshot",
        lambda panel_id, engine_sem: semantic_calls.append((panel_id, engine_sem)) or {"baseline": {}},
    )
    monkeypatch.setattr("qlik.watch.compute_semantic_diff", lambda old, new: [])
    monkeypatch.setattr(
        "qlik.watch.build_check_result_from_engine_snapshot",
        lambda **kwargs: CheckResult(
            panel_id=kwargs["panel_id"],
            panel_name=kwargs["panel_name"],
            file_name=None,
            sha256="abc123",
            previous_snapshot={},
            current_snapshot=kwargs["current_snapshot"],
            diff={"added": [], "removed": [], "changed": [{"filename": "x", "before": {}, "after": {}}]},
            first_run=False,
            skip_notification=False,
            qlik_app_id=kwargs["qlik_app_id"],
        ),
    )
    monkeypatch.setattr("qlik.watch._get_authorized_contacts", lambda *args, **kwargs: [{"email": "a@example.com"}])

    process_once(settings, service)

    assert len(FakeEngine.instances) == 2
    assert FakeEngine.instances[0].list_calls == ["app-123"]
    assert semantic_calls and semantic_calls[0][0] == 1
    assert repo.semantic_reads == [1]
    assert repo.semantic_writes == [(1, {"baseline": {}})]
    assert service.calls == []
    assert repo.added == []
