from __future__ import annotations

from typing import Any, Dict, List


def _describe(value: Any) -> str:
    if isinstance(value, dict):
        if "value" in value:
            inner = value["value"]
            if isinstance(inner, dict) and "qText" in inner:
                return str(inner.get("qText") or inner.get("qNum"))
            if isinstance(inner, (int, float)):
                return f"{inner}"
        if "rows" in value and isinstance(value["rows"], list):
            return f"{len(value['rows'])} linhas"
        return "objeto"
    if isinstance(value, list):
        return f"{len(value)} itens"
    return str(value)


def compute_semantic_diff(old_snapshot: Dict[str, Any] | None, new_snapshot: Dict[str, Any]) -> List[str]:
    """
    Compara KPIs, métricas e objetos e retorna frases em português.
    """
    old = old_snapshot or {}
    new = new_snapshot or {}
    lines: List[str] = []

    all_keys = set(old.keys()) | set(new.keys())
    for key in sorted(all_keys):
        before = old.get(key)
        after = new.get(key)
        if before is None and after is not None:
            lines.append(f"Nova métrica '{key}': {_describe(after)}.")
            continue
        if after is None and before is not None:
            lines.append(f"Métrica removida '{key}'.")
            continue
        if before != after:
            lines.append(f"Métrica '{key}' mudou de {_describe(before)} para {_describe(after)}.")

    return lines
