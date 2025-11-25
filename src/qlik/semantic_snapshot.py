from __future__ import annotations

import logging
from typing import Any, Dict, List

import pandas as pd

from qlik.engine_client import QlikEngineClient
from qlik.panel_metrics_config import PANEL_METRICS

logger = logging.getLogger("qlik.semantic_snapshot")


def _safe_serialize_df(df: pd.DataFrame, limit: int = 200) -> List[Dict[str, Any]]:
    """Converte DataFrame em lista de dicts limitada para JSON seguro."""
    limited = df.head(limit)
    return limited.to_dict(orient="records")


def capture_semantic_snapshot(panel_id: int, engine_client: QlikEngineClient) -> Dict[str, Any]:
    """
    Usa PANEL_METRICS para ler KPIs e HyperCubes via Qlik Engine.
    Retorna dict {metric_name: valor_serializavel}.
    """
    cfg = PANEL_METRICS.get(str(panel_id))
    if not cfg:
        logger.info("Nenhuma config semântica para panel_id=%s", panel_id)
        return {}

    app_id = cfg.get("app_id")
    objects = cfg.get("objects") or []
    snapshot: Dict[str, Any] = {}

    # Conecta uma vez por captura
    ws = engine_client._connect(app_id)  # noqa: SLF001
    try:
        doc_handle = engine_client.open_doc(ws, app_id)
        for entry in objects:
            name = entry.get("name") or entry.get("id") or entry.get("expression")
            typ = (entry.get("type") or "").lower()
            if not name or not typ:
                continue

            try:
                if typ == "expression":
                    val = engine_client.evaluate_expression(ws, doc_handle, entry["expression"])
                    snapshot[name] = {"type": "expression", "value": val}
                elif typ == "kpi":
                    if entry.get("expression"):
                        val = engine_client.evaluate_expression(ws, doc_handle, entry["expression"])
                        snapshot[name] = {"type": "kpi", "value": val}
                    elif entry.get("id"):
                        obj_handle = engine_client.get_object(ws, doc_handle, entry["id"])
                        layout = engine_client.get_layout(ws, obj_handle)
                        snapshot[name] = {"type": "kpi_layout", "layout": layout}
                elif typ == "hypercube":
                    df = engine_client.extract_hypercube(app_id, entry["id"])
                    snapshot[name] = {"type": "hypercube", "rows": _safe_serialize_df(df)}
            except Exception as exc:  # pragma: no cover - integrações externas
                logger.warning("Falha ao capturar %s (%s): %s", name, typ, exc)
    finally:
        try:
            ws.close()
        except Exception:
            pass

    return snapshot
