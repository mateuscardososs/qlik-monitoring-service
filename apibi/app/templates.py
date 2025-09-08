def _fmt_value(v, kind: str | None):
    if v is None:
        return "-"
    try:
        if kind == "money":
            return f"R$ {float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        if kind == "int":
            return f"{int(float(v)):,}".replace(",", ".")
        if kind == "number":
            return f"{float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        pass
    return str(v)

def kpi_update_message(dashboard_name: str, items: list[dict], qlik_host: str | None = None, app_id: str | None = None) -> str:
    """
    items: [{title, value, sheet_id?, format?}, ...]
    """
    lines = [f"*{dashboard_name}*"]
    for it in items:
        title = it.get("title") or "-"
        val = _fmt_value(it.get("value"), it.get("format"))
        sheet_id = it.get("sheet_id")
        if sheet_id and qlik_host and app_id:
            link = f"https://{qlik_host}/sense/app/{app_id}/sheet/{sheet_id}/state/analysis"
            lines.append(f"• *{title}:* {val}\n  {link}")
        else:
            lines.append(f"• *{title}:* {val}")
    return "\n".join(lines)
