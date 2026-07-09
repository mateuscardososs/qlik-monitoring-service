from dotenv import load_dotenv
load_dotenv()

import os
from pprint import pprint
from typing import Any, Dict, List, Optional

from qlik.engine_client import QlikEngineClient

APP_ID = "163dfa4f-c4a8-4584-97b5-3510cf787fe2"
OBJECTS = [
    "11c2289c-c76b-49d5-a7d1-0c576bf2ecbc",
    "kFPmPA",
]

FORCE_SELECT_KFPMPA = os.getenv("FORCE_SELECT_KFPMPA", "").strip().lower() in {
    "1",
    "true",
    "yes",
    "sim",
}
KFPMPA_VALUE_TEXT = os.getenv("KFPMPA_VALUE", "").strip() or None

c = QlikEngineClient.from_env()
c.open_doc(APP_ID)

def _is_truthy(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "sim", "y", "s"}:
            return True
        if normalized in {"false", "0", "no", "nao", "n"}:
            return False
        return None
    if isinstance(value, dict):
        if "value" in value:
            return _is_truthy(value.get("value"))
        if value.get("qText") not in (None, ""):
            return _is_truthy(value.get("qText"))
        if value.get("qNum") not in (None, ""):
            return _is_truthy(value.get("qNum"))
        if value.get("text") not in (None, ""):
            return _is_truthy(value.get("text"))
    return None


def _summarize_list_object(layout: Dict[str, Any]) -> Dict[str, Any]:
    list_obj = layout.get("qListObject") or {}
    dim_info = list_obj.get("qDimensionInfo") or {}
    state_counts = dim_info.get("qStateCounts") or {}

    field_defs = dim_info.get("qFieldDefs") or dim_info.get("qGroupFieldDefs") or []
    field_name = None
    if isinstance(field_defs, list) and field_defs:
        field_name = field_defs[0]
    elif isinstance(field_defs, str):
        field_name = field_defs
    if not field_name:
        field_name = dim_info.get("qFallbackTitle")

    selected_values: List[str] = []
    pages = list_obj.get("qDataPages") or []
    for page in pages:
        for row in page.get("qMatrix") or []:
            for cell in row:
                if not isinstance(cell, dict):
                    continue
                if cell.get("qState") in {"S", "XS", "L"}:
                    text = cell.get("qText")
                    if text is not None:
                        selected_values.append(str(text))

    return {
        "field_name": field_name,
        "selected_count": state_counts.get("qSelected"),
        "state_counts": state_counts,
        "selected_values": selected_values,
    }


def _fetch_list_values(object_id: str, max_values: int = 50) -> List[Dict[str, Any]]:
    handle = c._get_object_handle(object_id)
    layout = c.get_object_layout(object_id)
    list_obj = layout.get("qListObject") or {}
    dim_info = list_obj.get("qDimensionInfo") or {}
    cardinal = dim_info.get("qCardinal")
    height = max_values
    if isinstance(cardinal, int) and cardinal > 0:
        height = min(cardinal, max_values)

    try:
        result = c._send_request(
            "GetListObjectData",
            {
                "qPath": "/qListObjectDef",
                "qPages": [{"qLeft": 0, "qTop": 0, "qWidth": 1, "qHeight": height}],
            },
            handle=handle,
        )
    except Exception:
        return []

    values: List[Dict[str, Any]] = []
    for page in result.get("qDataPages") or []:
        for row in page.get("qMatrix") or []:
            for cell in row:
                if not isinstance(cell, dict):
                    continue
                values.append(
                    {
                        "text": cell.get("qText"),
                        "state": cell.get("qState"),
                        "num": cell.get("qNum"),
                        "elem": cell.get("qElemNumber"),
                    }
                )
    return values


def _summarize_selection_object(layout: Dict[str, Any]) -> Dict[str, Any]:
    sel_obj = layout.get("qSelectionObject") or {}
    selections = sel_obj.get("qSelections") or []
    summarized = []
    for sel in selections:
        if not isinstance(sel, dict):
            continue
        summarized.append(
            {
                "field": sel.get("qField"),
                "selected_count": sel.get("qSelectedCount"),
                "selected": sel.get("qSelected"),
            }
        )
    return {"selections": summarized}


def _force_select_list_value(object_id: str, value_text: Optional[str] = None) -> Dict[str, Any]:
    handle = c._get_object_handle(object_id)
    values = _fetch_list_values(object_id, max_values=200)
    if not values:
        return {"status": "no_values"}

    chosen = None
    if value_text:
        for entry in values:
            if str(entry.get("text")).strip().lower() == value_text.strip().lower():
                chosen = entry
                break
    if chosen is None:
        chosen = values[0]

    elem = chosen.get("elem")
    if elem is None:
        return {"status": "missing_elem", "chosen": chosen}

    c._send_request(
        "SelectListObjectValues",
        {"qPath": "/qListObjectDef", "qValues": [elem], "qToggleMode": False, "qSoftLock": False},
        handle=handle,
    )
    return {"status": "selected", "chosen": chosen}


def inspect_object(oid: str) -> Dict[str, Any]:
    info: Dict[str, Any] = {"id": oid}

    props = c._get_object_properties(oid)
    layout = c.get_object_layout(oid)

    qinfo = props.get("qInfo") or layout.get("qInfo") or {}
    qmeta = props.get("qMetaDef") or {}
    info["type"] = qinfo.get("qType")
    info["generic_type"] = props.get("qGenericType")
    info["title"] = qmeta.get("title") or props.get("title") or layout.get("title")

    if info["type"] in {"kpi", "masterobject"}:
        info["kpi_value"] = c.get_kpi_value(oid)
    else:
        info["kpi_value"] = None

    if "qListObject" in layout:
        info["list_object"] = _summarize_list_object(layout)
        selected_count = info["list_object"].get("selected_count") or 0
        info["list_object_is_selected"] = bool(selected_count)
        info["list_values_preview"] = _fetch_list_values(oid, max_values=50)

    if "qSelectionObject" in layout:
        info["selection_object"] = _summarize_selection_object(layout)

    # tenta inferir um booleano simples para o objeto
    truthy = None
    if info.get("kpi_value"):
        truthy = _is_truthy(info["kpi_value"])
    if truthy is None and info.get("list_object_is_selected") is not None:
        truthy = info.get("list_object_is_selected")
    info["truthy_guess"] = truthy

    return info


if FORCE_SELECT_KFPMPA:
    try:
        result = _force_select_list_value("kFPmPA", value_text=KFPMPA_VALUE_TEXT)
        print(f"[force_select] {result}")
    except Exception as exc:
        print(f"[force_select] error: {exc}")

out = {}
for oid in OBJECTS:
    try:
        out[oid] = inspect_object(oid)
    except Exception as exc:
        out[oid] = {"id": oid, "error": str(exc)}

c.close()
pprint(out)
