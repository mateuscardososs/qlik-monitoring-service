from __future__ import annotations

import logging
from typing import Any, Dict, List, Callable

import pandas as pd
from sqlalchemy.orm import Session

from qlik.engine_client import QlikEngineClient
from qlik.panel_metrics_config import get_panel_config
from utils.database import get_session

logger = logging.getLogger("qlik.semantic_snapshot")


def _safe_serialize_df(df: pd.DataFrame, limit: int = 200) -> List[Dict[str, Any]]:
    """Converte DataFrame em lista de dicts limitada para JSON seguro."""
    limited = df.head(limit)
    return limited.to_dict(orient="records")


def capture_semantic_snapshot(
    panel_id: int,
    engine_client: QlikEngineClient,
    session_factory: Callable[[], Session] | None = None,
) -> Dict[str, Any]:
    """
    Lê configuração do painel no banco (panel_objects) e captura KPIs/Hypercubes via Qlik Engine.
    Retorna dict {metric_name: valor_serializavel}.
    """
    session_factory = session_factory or get_session

    try:
        with session_factory() as db:
            cfg = get_panel_config(db, panel_id)
    except Exception as exc:
        logger.info("Nenhuma config semantica para panel_id=%s: %s", panel_id, exc)
        return {}

    app_id = cfg.get("app_id")
    objects = cfg.get("objects") or []
    snapshot: Dict[str, Any] = {}

    # Conecta uma vez por captura
    try:
        engine_client.open_doc(app_id)
    except Exception as exc:  # pragma: no cover - integrações externas
        logger.warning("Falha ao abrir app %s: %s", app_id, exc)
        return {}

    try:
        for entry in objects:
            name = entry.get("name") or entry.get("id") or entry.get("expression")
            typ = (entry.get("type") or "").lower()
            if not name or not typ:
                continue

            try:
                if typ == "expression" and entry.get("id"):
                    val = engine_client.evaluate_ex(entry["id"])
                    snapshot[name] = {"type": "expression", "value": val}
                elif typ == "kpi" and entry.get("id"):
                    snapshot[name] = {"type": "kpi", "value": engine_client.get_kpi_value(entry["id"])}
                elif typ == "hypercube" and entry.get("id"):
                    layout = engine_client.get_object_layout(entry["id"])
                    snapshot[name] = {"type": "hypercube_layout", "layout": layout}
            except Exception as exc:  # pragma: no cover - integrações externas
                logger.warning("Falha ao capturar %s (%s): %s", name, typ, exc)
    finally:
        engine_client.close()

    return snapshot
