from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_admin_javascript_contains_operational_actions_and_endpoints():
    javascript = (ROOT / "src" / "api" / "admin_static" / "admin.js").read_text(encoding="utf-8")

    assert "/admin/api/notification-control" in javascript
    assert "/send-email" in javascript
    assert "/filters/test" in javascript
    assert "/notifications/${deliveryId}" in javascript
    assert "data-toggle-panel-notifications" in javascript
    assert "data-toggle-rule-notifications" in javascript
    assert "data-delivery-details" in javascript


def test_admin_shell_has_operational_status_and_toast_regions():
    html = (ROOT / "src" / "api" / "admin_static" / "index.html").read_text(encoding="utf-8")

    assert 'id="service-indicators"' in html
    assert 'id="toast-region"' in html
    assert 'id="login-form"' in html
