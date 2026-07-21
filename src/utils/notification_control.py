from __future__ import annotations

from sqlalchemy.orm import Session

from utils.database import NotificationControl, Panel, PanelNotificationRule


CONTROL_ID = 1


def get_notification_control(session: Session, *, create: bool = False) -> NotificationControl:
    control = session.get(NotificationControl, CONTROL_ID)
    if control is None:
        control = NotificationControl(id=CONTROL_ID, notifications_paused=False)
        if create:
            session.add(control)
            session.flush()
    return control


def automatic_pause_reason(
    session: Session,
    *,
    panel: Panel | None = None,
    rule: PanelNotificationRule | None = None,
) -> str | None:
    control = get_notification_control(session)
    if control.notifications_paused:
        return "system_paused"
    if panel is not None and panel.notifications_paused:
        return "panel_paused"
    if rule is not None and rule.notifications_paused:
        return "rule_paused"
    return None
