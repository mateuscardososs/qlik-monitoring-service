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
    assert "Selecione quem receberá" in javascript
    assert 'contactId === "all" ? null : Number(contactId)' in javascript
    assert "data-filter-builder" in javascript
    assert "data-builder-add-filter" in javascript
    assert "data-builder-preview" in javascript
    assert "Mostrar JSON avançado" in javascript
    assert "**CURRENT_YEAR**" in javascript
    assert "**CURRENT_MONTH_SHORT**" in javascript
    assert "**PREVIOUS_YEAR**" in javascript
    assert "**PREVIOUS_MONTH_SHORT**" in javascript
    assert "/fields/${encodeURIComponent(filter.field)}/values" in javascript
    assert "Forçar novo envio" in javascript
    assert "duplicate_manual_delivery" in javascript
    assert "Horário salvo e executado em UTC" in javascript
    assert "app_timezone" in javascript


def test_admin_shell_has_operational_status_and_toast_regions():
    html = (ROOT / "src" / "api" / "admin_static" / "index.html").read_text(encoding="utf-8")

    assert 'id="service-indicators"' in html
    assert 'id="toast-region"' in html
    assert 'id="login-form"' in html
    assert 'src="/admin/static/trf5-logo.svg"' in html
    assert 'class="skip-link"' in html
    assert 'id="main-content"' in html
    assert 'id="breadcrumb-current"' in html
    assert 'aria-label="Navegação principal"' in html


def test_admin_javascript_enhances_dynamic_accessibility():
    javascript = (ROOT / "src" / "api" / "admin_static" / "admin.js").read_text(encoding="utf-8")

    assert 'aria-current", "page"' in javascript
    assert 'role="dialog" aria-modal="true"' in javascript
    assert 'event.key === "Escape"' in javascript
    assert 'header.setAttribute("scope", "col")' in javascript
