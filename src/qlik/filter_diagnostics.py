from __future__ import annotations

import logging
import math
import re
from typing import Any, Dict, List

from qlik.engine_client import QlikEngineClient
from qlik.semantic_snapshot import _capture_objects_current_state, resolve_dynamic_filter_tokens

logger = logging.getLogger("qlik.filter_diagnostics")


def _normalized(value: Any) -> str:
    return str(value or "").strip().casefold()


def _numeric(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _value_matches(candidate: Dict[str, Any], requested: Any) -> bool:
    if _normalized(candidate.get("text")) == _normalized(requested):
        return True
    candidate_num = _numeric(candidate.get("num"))
    requested_num = _numeric(requested)
    return candidate_num is not None and requested_num is not None and candidate_num == requested_num


def _merge_selections(base: List[Dict[str, Any]], extra: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for selection in list(base or []) + list(extra or []):
        if not isinstance(selection, dict):
            continue
        field = str(selection.get("field") or "").strip()
        values = selection.get("values")
        if not field or not isinstance(values, list) or not values:
            continue
        key = field.casefold()
        if key not in merged:
            order.append(key)
        merged[key] = {"field": field, "values": values}
    return [merged[key] for key in order]


def _object_has_data(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    item_type = str(item.get("type") or "").lower()
    if item_type == "kpi":
        value = item.get("value")
        return isinstance(value, dict) and (value.get("qText") is not None or value.get("qNum") is not None)
    if item_type == "expression":
        return item.get("value") not in (None, {}, [])
    return bool(item.get("rows") or item.get("data_matrix") or (item.get("pivot_preview") or {}).get("rows"))


def _sample_item(item: Dict[str, Any]) -> Dict[str, Any]:
    item_type = str(item.get("type") or "").lower()
    if item_type in {"kpi", "expression"}:
        return {"type": item_type, "value": item.get("value")}
    return {
        "type": item_type or "hypercube",
        "object_type": item.get("object_type"),
        "title": item.get("title"),
        "rows": (item.get("rows") or [])[:3],
    }


def _suggestion_term(value: str) -> str:
    words = [word for word in re.findall(r"[\wÀ-ÿ]+", value, flags=re.UNICODE) if len(word) >= 4]
    return words[-1] if words else value


def diagnose_filters(
    *,
    engine_client: QlikEngineClient,
    app_id: str,
    filter_config: Dict[str, Any] | None,
    objects: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Validate filter fields/values and preview monitored objects in the same Qlik session."""
    resolved = resolve_dynamic_filter_tokens(filter_config or {})
    base_selections = resolved.get("selections") or []
    scenarios = resolved.get("scenarios") or []
    contexts = [{"name": "Filtro principal", "selections": base_selections}]
    for scenario in scenarios:
        if not isinstance(scenario, dict):
            continue
        contexts.append(
            {
                "name": str(scenario.get("name") or "Cenário"),
                "selections": _merge_selections(base_selections, scenario.get("selections") or []),
            }
        )

    try:
        engine_client.open_doc(app_id)
        fields = engine_client.get_available_fields()
    except Exception:
        engine_client.close()
        raise
    field_lookup = {_normalized(field.get("name")): field for field in fields}
    value_cache: Dict[tuple[str, str], Dict[str, Any]] = {}
    fields_found: Dict[str, Dict[str, Any]] = {}
    fields_not_found: set[str] = set()
    values_found: Dict[tuple[str, str], Dict[str, Any]] = {}
    values_not_found: Dict[tuple[str, str], Dict[str, Any]] = {}
    context_results: List[Dict[str, Any]] = []
    fields_requested: List[str] = []

    try:
        for context in contexts:
            valid_selections: List[Dict[str, Any]] = []
            context_invalid = False

            for selection in context["selections"]:
                if not isinstance(selection, dict):
                    continue
                requested_field = str(selection.get("field") or "").strip()
                requested_values = selection.get("values") or []
                if requested_field and requested_field not in fields_requested:
                    fields_requested.append(requested_field)
                actual_field = field_lookup.get(_normalized(requested_field))
                if actual_field is None:
                    fields_not_found.add(requested_field)
                    context_invalid = True
                    continue

                actual_name = str(actual_field["name"])
                fields_found[_normalized(requested_field)] = {
                    "requested": requested_field,
                    "actual": actual_name,
                }
                actual_values: List[str] = []
                selection_valid = True
                for requested_value in requested_values:
                    requested_text = str(requested_value)
                    cache_key = (actual_name.casefold(), requested_text.casefold())
                    lookup = value_cache.get(cache_key)
                    if lookup is None:
                        lookup = engine_client.get_field_values(actual_name, limit=20, search=requested_text)
                        candidates = lookup.get("values") or []
                        exact = next((item for item in candidates if _value_matches(item, requested_value)), None)
                        if exact is None and _numeric(requested_value) is not None:
                            numeric_lookup = engine_client.get_field_values(actual_name, limit=1000)
                            exact = next(
                                (
                                    item
                                    for item in (numeric_lookup.get("values") or [])
                                    if _value_matches(item, requested_value)
                                ),
                                None,
                            )
                        if exact is None:
                            suggestion_term = _suggestion_term(requested_text)
                            suggestion_lookup = engine_client.get_field_values(
                                actual_name,
                                limit=20,
                                search=suggestion_term,
                            )
                            lookup = {**lookup, "suggestions": suggestion_lookup.get("values") or []}
                        else:
                            lookup = {**lookup, "exact": exact}
                        value_cache[cache_key] = lookup

                    exact = lookup.get("exact")
                    result_key = (actual_name.casefold(), requested_text.casefold())
                    if exact:
                        exact_text = str(exact.get("text") or "")
                        actual_values.append(exact_text)
                        values_found[result_key] = {
                            "field": actual_name,
                            "requested": requested_text,
                            "actual": exact_text,
                        }
                    else:
                        selection_valid = False
                        context_invalid = True
                        values_not_found[result_key] = {
                            "field": actual_name,
                            "requested": requested_text,
                            "suggestions": [item.get("text") for item in lookup.get("suggestions") or []],
                        }

                if selection_valid and actual_values:
                    valid_selections.append({"field": actual_name, "values": actual_values})

            context_result: Dict[str, Any] = {
                "name": context["name"],
                "selections_applied": [],
                "objects_read": [],
                "objects_with_data": [],
                "objects_empty": [],
                "sample": {},
                "final_active_selections": [],
                "ignored_filters": [],
            }
            if context_invalid:
                context_result["skipped"] = True
                context_result["ignored_filters"] = context["selections"]
                context_results.append(context_result)
                continue

            engine_client.clear_all()
            if valid_selections:
                final_active = engine_client.apply_selections(valid_selections, validate_activation=True)
                context_result["final_active_selections"] = final_active or []
            context_result["selections_applied"] = valid_selections
            snapshot = _capture_objects_current_state(
                objects=objects,
                engine_client=engine_client,
                expected_filter_fields=[item["field"] for item in valid_selections],
            )
            for obj in objects:
                object_name = obj.get("name") or obj.get("id")
                object_summary = {
                    "id": obj.get("id"),
                    "name": object_name,
                    "type": obj.get("type"),
                }
                context_result["objects_read"].append(object_summary)
                captured = snapshot.get(object_name)
                if _object_has_data(captured):
                    context_result["objects_with_data"].append(object_summary)
                    context_result["sample"][str(object_name)] = _sample_item(captured)
                else:
                    context_result["objects_empty"].append(object_summary)
            context_results.append(context_result)
    finally:
        engine_client.close()

    found_fields = list(fields_found.values())
    missing_fields = sorted(value for value in fields_not_found if value)
    found_values = list(values_found.values())
    missing_values = list(values_not_found.values())
    objects_read = [item for context in context_results for item in context["objects_read"]]
    objects_with_data = [item for context in context_results for item in context["objects_with_data"]]
    objects_empty = [item for context in context_results for item in context["objects_empty"]]
    selections_applied = [
        {"context": context["name"], **selection}
        for context in context_results
        for selection in context["selections_applied"]
    ]
    final_active_selections = [
        {"context": context["name"], **selection}
        for context in context_results
        for selection in context["final_active_selections"]
    ]
    ignored_filters = [
        {"context": context["name"], **selection}
        for context in context_results
        for selection in context["ignored_filters"]
        if isinstance(selection, dict)
    ]

    if missing_fields:
        message = f"Campo não encontrado: {missing_fields[0]}"
        status = "invalid"
    elif missing_values:
        first = missing_values[0]
        message = f"Valor não encontrado em {first['field']}: {first['requested']}"
        status = "invalid"
    elif objects_with_data:
        message = "Filtros válidos. O Qlik retornou dados para os objetos monitorados."
        status = "ok"
    elif objects_read:
        message = "O campo existe e o valor existe, mas os objetos monitorados retornaram vazio."
        status = "empty"
    else:
        message = "Filtros válidos, mas não há objetos ativos para testar."
        status = "no_objects"

    return {
        "status": status,
        "message": message,
        "resolved_filters": resolved,
        "fields_requested": fields_requested,
        "fields_found": found_fields,
        "fields_not_found": missing_fields,
        "values_found": found_values,
        "values_not_found": missing_values,
        "selections_applied": selections_applied,
        "final_active_selections": final_active_selections,
        "ignored_filters": ignored_filters,
        "objects_read": objects_read,
        "objects_with_data": objects_with_data,
        "objects_empty": objects_empty,
        "sample": {context["name"]: context["sample"] for context in context_results},
        "contexts": context_results,
        "selection_path": "qlik.engine_client.QlikEngineClient.apply_selections",
    }
