from __future__ import annotations

import logging
from typing import Any, Dict, Callable

from sqlalchemy.orm import Session

from qlik.engine_client import QlikEngineClient
from qlik.panel_metrics_config import get_panel_config
from utils.database import get_session

logger = logging.getLogger("qlik.semantic_snapshot")


def capture_semantic_snapshot(
    panel_id: int,
    engine_client: QlikEngineClient,
    session_factory: Callable[[], Session] | None = None,
) -> Dict[str, Any]:

    session_factory = session_factory or get_session

    with session_factory() as db:
        cfg = get_panel_config(db, panel_id)

    app_id = cfg["app_id"]
    objects = cfg["objects"]
    scenarios = cfg.get("scenarios", [])

    result: Dict[str, Any] = {}

    engine_client.open_doc(app_id)

    try:
        # Se não houver cenários, captura padrão
        if not scenarios:
            result["default"] = _capture_objects(engine_client, objects)
            return result

        # Captura por cenário (1G, 2G, etc)
        for scenario in scenarios:
            name = scenario["name"]
            selections = scenario.get("selections", [])

            engine_client.clear_selections()
            engine_client.apply_selections(selections)

            snapshot = _capture_objects(engine_client, objects)

            result[name] = {
                "selections": selections,
                "snapshot": snapshot,
            }

    finally:
        engine_client.close()

    return result


def _capture_objects(engine_client: QlikEngineClient, objects):
    snapshot: Dict[str, Any] = {}

    for entry in objects:
        name = entry["name"]
        typ = entry["type"]

        try:
            if typ == "kpi":
                snapshot[name] = engine_client.get_kpi_value(entry["id"])
        except Exception as exc:
            print("ERRO AO CAPTURAR:", name, exc)
            raise

    return snapshot
