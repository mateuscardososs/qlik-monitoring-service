from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any


FREQUENCY_DELTAS = {
    "daily": timedelta(days=1),
    "weekly": timedelta(days=7),
    "monthly": timedelta(days=30),
}


def normalize_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def rule_interval(rule: Any) -> timedelta | None:
    frequency = str(getattr(rule, "frequency", "") or "").lower()
    interval_seconds = getattr(rule, "interval_seconds", None)
    if interval_seconds and interval_seconds > 0:
        return timedelta(seconds=interval_seconds)
    if frequency == "interval":
        return None
    return FREQUENCY_DELTAS.get(frequency)


def next_rule_run(rule: Any, now: datetime) -> datetime | None:
    interval = rule_interval(rule)
    if interval is None:
        return None
    last_sent = normalize_datetime(getattr(rule, "last_sent_at", None))
    return (last_sent + interval) if last_sent else now


def is_rule_due(rule: Any, now: datetime) -> bool:
    frequency = str(getattr(rule, "frequency", "") or "").lower()
    if frequency == "on_change_only":
        return False
    next_run = next_rule_run(rule, now)
    return next_run is not None and now >= next_run


def rule_reference_period(rule: Any, now: datetime) -> str:
    frequency = str(getattr(rule, "frequency", "") or "").lower()
    interval_seconds = int(getattr(rule, "interval_seconds", 0) or 0)
    if interval_seconds > 0:
        return f"interval:{int(now.timestamp()) // interval_seconds}"
    if frequency == "daily":
        return f"daily:{now.date().isoformat()}"
    if frequency == "weekly":
        year, week, _ = now.isocalendar()
        return f"weekly:{year}-W{week:02d}"
    if frequency == "monthly":
        return f"monthly:{now:%Y-%m}"
    if frequency == "interval":
        return f"interval:{now:%Y-%m-%dT%H:%M}"
    return f"change:{now:%Y-%m-%dT%H:%M}"
