from __future__ import annotations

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
