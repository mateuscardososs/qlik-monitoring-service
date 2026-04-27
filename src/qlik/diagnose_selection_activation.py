from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv

from configs.settings import load_settings
from qlik.engine_client import QlikEngineClient
from qlik.panel_metrics_config import get_panel_config
from utils.database import get_session, init_engine

load_dotenv()

logger = logging.getLogger("qlik.selection_activation_diagnose")


def _normalize(value: Any) -> str:
    return str(value or "").strip().lower()


def _extract_pivot_signal(pivot_data: Dict[str, Any]) -> Dict[str, Any]:
    rows = pivot_data.get("rows") or []
    return {
        "rows": len(rows),
        "first_row": rows[0] if rows else None,
    }


def _field_is_active(selections: List[Dict[str, Any]], field_name: str) -> bool:
    target = _normalize(field_name)
    for item in selections:
        if _normalize(item.get("field")) == target:
            return True
    return False


def _read_kpi_and_pivot(client: QlikEngineClient, kpi_id: str, pivot_id: str) -> Dict[str, Any]:
    kpi = client.get_kpi_value(kpi_id)
    pivot = client.get_hypercube_data(pivot_id, max_rows=3, max_cols=20)
    return {
        "kpi": {"qText": kpi.get("qText"), "qNum": kpi.get("qNum")},
        "pivot": _extract_pivot_signal(pivot),
    }


def _select_via_field_handle(
    client: QlikEngineClient,
    *,
    field: str,
    values: List[Any],
    state_name: str = "$",
) -> Dict[str, Any]:
    field_result = client._send_request(  # noqa: SLF001 - diagnostic tool
        "GetField",
        {"qFieldName": field, "qStateName": state_name},
        handle=client._require_doc_handle(),  # noqa: SLF001 - diagnostic tool
    )
    field_handle = (field_result.get("qReturn") or {}).get("qHandle")
    if field_handle is None:
        return {"ok": False, "error": "field_handle_missing"}

    payload_values = [{"qText": str(value)} for value in values]
    select_result = client._send_request(
        "SelectValues",
        {"qFieldValues": payload_values, "qToggleMode": False, "qSoftLock": False},
        handle=field_handle,
    )
    return {
        "ok": True,
        "field_handle": field_handle,
        "select_result": select_result,
        "payload_values": payload_values,
    }


def _select_via_session_list_object(
    client: QlikEngineClient,
    *,
    field: str,
    values: List[Any],
    state_name: str = "$",
) -> Dict[str, Any]:
    session_id: Optional[str] = None
    try:
        created = client._send_request(  # noqa: SLF001 - diagnostic tool
            "CreateSessionObject",
            {
                "qInfo": {"qType": "diag-selection-list"},
                "qListObjectDef": {
                    "qStateName": state_name,
                    "qDef": {"qFieldDefs": [field]},
                    "qInitialDataFetch": [{"qTop": 0, "qLeft": 0, "qHeight": 5000, "qWidth": 1}],
                },
            },
            handle=client._require_doc_handle(),  # noqa: SLF001 - diagnostic tool
        )
        handle = (created.get("qReturn") or {}).get("qHandle")
        if handle is None:
            return {"ok": False, "error": "list_object_handle_missing"}

        layout = client._send_request("GetLayout", {}, handle=handle).get("qLayout", {})
        session_id = (layout.get("qInfo") or {}).get("qId")
        list_obj = layout.get("qListObject") or {}
        pages = list_obj.get("qDataPages") or []

        wanted = {_normalize(value) for value in values}
        elem_numbers: List[int] = []
        matched_cells: List[Dict[str, Any]] = []
        for page in pages:
            for row in page.get("qMatrix") or []:
                if not isinstance(row, list):
                    continue
                for cell in row:
                    if not isinstance(cell, dict):
                        continue
                    elem = cell.get("qElemNumber")
                    if not isinstance(elem, int):
                        continue
                    qtext = _normalize(cell.get("qText"))
                    qnum = _normalize(cell.get("qNum"))
                    if qtext in wanted or qnum in wanted:
                        elem_numbers.append(elem)
                        matched_cells.append(
                            {"qText": cell.get("qText"), "qNum": cell.get("qNum"), "qState": cell.get("qState")}
                        )

        if not elem_numbers:
            return {
                "ok": False,
                "error": "no_matching_values_in_list_object",
                "sample_values": [
                    {
                        "qText": cell.get("qText"),
                        "qNum": cell.get("qNum"),
                        "qState": cell.get("qState"),
                    }
                    for page in pages
                    for row in (page.get("qMatrix") or [])
                    if isinstance(row, list)
                    for cell in row
                    if isinstance(cell, dict)
                ][:20],
            }

        select_result = client._send_request(
            "SelectListObjectValues",
            {"qPath": "/qListObjectDef", "qValues": elem_numbers, "qToggleMode": False, "qSoftLock": False},
            handle=handle,
        )
        return {
            "ok": True,
            "matched_elem_numbers": elem_numbers,
            "matched_cells": matched_cells,
            "select_result": select_result,
        }
    finally:
        if session_id:
            try:
                client._send_request("DestroySessionObject", {"qId": session_id}, handle=client._require_doc_handle())
            except Exception:
                pass


@dataclass
class AttemptReport:
    method: str
    field: str
    values: List[Any]
    api_result: Dict[str, Any]
    current_selections: List[Dict[str, Any]]
    field_active: bool
    kpi: Dict[str, Any]
    pivot: Dict[str, Any]
    error: Optional[str] = None


def _run_attempt(
    client: QlikEngineClient,
    *,
    method: str,
    field: str,
    values: List[Any],
    kpi_id: str,
    pivot_id: str,
    state_name: str = "$",
) -> AttemptReport:
    client.clear_all()
    try:
        if method == "field_handle":
            api_result = _select_via_field_handle(client, field=field, values=values, state_name=state_name)
        elif method == "session_list_object":
            api_result = _select_via_session_list_object(client, field=field, values=values, state_name=state_name)
        else:
            return AttemptReport(
                method=method,
                field=field,
                values=values,
                api_result={},
                current_selections=[],
                field_active=False,
                kpi={},
                pivot={},
                error=f"unknown_method:{method}",
            )

        selections = client.get_current_selections()
        signals = _read_kpi_and_pivot(client, kpi_id, pivot_id)
        return AttemptReport(
            method=method,
            field=field,
            values=values,
            api_result=api_result,
            current_selections=selections,
            field_active=_field_is_active(selections, field),
            kpi=signals["kpi"],
            pivot=signals["pivot"],
        )
    except Exception as exc:
        return AttemptReport(
            method=method,
            field=field,
            values=values,
            api_result={},
            current_selections=[],
            field_active=False,
            kpi={},
            pivot={},
            error=str(exc),
        )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    panel_id = int(os.getenv("DIAG_PANEL_ID", "1"))
    kpi_id = os.getenv("DIAG_KPI_ID", "mRAdwgV").strip()
    pivot_id = os.getenv("DIAG_PIVOT_ID", "JQEwDK").strip()
    state_name = os.getenv("DIAG_STATE_NAME", "$").strip() or "$"

    settings = load_settings()
    init_engine(settings.database_url)

    with get_session() as db:
        cfg = get_panel_config(db, panel_id)

    app_id = cfg.get("app_id")
    selections = [item for item in (cfg.get("selections") or []) if isinstance(item, dict)]

    if not app_id:
        raise RuntimeError(f"Painel {panel_id} sem app_id")

    methods = ["field_handle", "session_list_object"]
    report: Dict[str, Any] = {
        "panel_id": panel_id,
        "app_id": app_id,
        "kpi_id": kpi_id,
        "pivot_id": pivot_id,
        "state_name": state_name,
        "selection_inputs": selections,
        "attempts": [],
    }

    client = QlikEngineClient(settings)
    try:
        client.open_doc(app_id)
        for selection in selections:
            field = str(selection.get("field") or "").strip()
            values = selection.get("values") if isinstance(selection.get("values"), list) else []
            if not field or not values:
                continue
            for method in methods:
                attempt = _run_attempt(
                    client,
                    method=method,
                    field=field,
                    values=values,
                    kpi_id=kpi_id,
                    pivot_id=pivot_id,
                    state_name=state_name,
                )
                report["attempts"].append(asdict(attempt))
    finally:
        client.close()

    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
