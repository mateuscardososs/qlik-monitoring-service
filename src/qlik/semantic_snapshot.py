from __future__ import annotations

import logging
from typing import Any, Dict, List, Callable, Optional, Tuple

import pandas as pd
from sqlalchemy.orm import Session

from qlik.engine_client import QlikEngineClient
from qlik.panel_metrics_config import get_panel_config
from utils.database import get_session

logger = logging.getLogger("qlik.semantic_snapshot")


def _safe_serialize_df(df: pd.DataFrame, limit: int = 200) -> List[Dict[str, Any]]:
    limited = df.head(limit)
    return limited.to_dict(orient="records")


def _capture_objects_current_state(
    *,
    objects: List[Dict[str, Any]],
    engine_client: QlikEngineClient,
) -> Dict[str, Any]:
    """
    Captura o snapshot no estado atual do app (seleções atuais já aplicadas).
    Retorna dict {metric_name: {"type": ..., ...}}.
    """
    snapshot: Dict[str, Any] = {}

    for entry in objects:
        name = entry.get("name") or entry.get("id") or entry.get("expression")
        typ = (entry.get("type") or "").lower()
        obj_id = entry.get("id")

        if not name or not typ:
            continue

        try:
            if typ == "expression" and obj_id:
                val = engine_client.evaluate_ex(obj_id)
                snapshot[name] = {"type": "expression", "value": val}

            elif typ == "kpi" and obj_id:
                snapshot[name] = {"type": "kpi", "value": engine_client.get_kpi_value(obj_id)}

            elif typ == "hypercube" and obj_id:
                layout = engine_client.get_object_layout(obj_id)
                snapshot[name] = {"type": "hypercube_layout", "layout": layout}

            else:
                # tipos desconhecidos ficam ignorados
                continue

        except Exception as exc:  # integrações externas
            logger.warning("Falha ao capturar %s (%s): %s", name, typ, exc)

    return snapshot


def capture_semantic_snapshot(
    panel_id: int,
    engine_client: QlikEngineClient,
    session_factory: Callable[[], Session] | None = None,
    *,
    include_baseline: bool = True,
    include_scenarios: bool = True,
    clear_before_baseline: bool = True,
) -> Dict[str, Any]:
    """
    Lê configuração do painel no banco (panels/panel_objects) e captura KPIs/Hypercubes via Qlik Engine.

    Retorno padrão:
    {
      "baseline": {...},              # opcional
      "scenarios": {"1G": {...}, ...} # opcional
    }

    Obs: baseline = sem filtros (ClearAll).
    cenários = aplica selections do filter_config.scenarios.
    """
    session_factory = session_factory or get_session

    # 1) Lê config do banco
    try:
        with session_factory() as db:
            cfg = get_panel_config(db, panel_id)
    except Exception as exc:
        logger.exception("Falha ao carregar config do painel panel_id=%s: %s", panel_id, exc)
        return {}

    app_id = cfg.get("app_id")
    objects = cfg.get("objects") or []
    scenarios = cfg.get("scenarios") or []

    if not app_id:
        logger.warning("Painel %s sem qlik_app_id (app_id vazio).", panel_id)
        return {}

    # 2) Abre app uma vez
    try:
        engine_client.open_doc(app_id)
    except Exception as exc:
        logger.exception("Falha ao abrir app %s do painel %s: %s", app_id, panel_id, exc)
        return {}

    result: Dict[str, Any] = {}

    try:
        # 3) baseline (sem filtro)
        if include_baseline:
            try:
                if clear_before_baseline:
                    engine_client.clear_all()
                result["baseline"] = _capture_objects_current_state(objects=objects, engine_client=engine_client)
            except Exception as exc:
                logger.exception("Falha ao capturar baseline do painel %s: %s", panel_id, exc)
                result["baseline"] = {}

        # 4) cenários (com filtro)
        if include_scenarios and scenarios:
            scenarios_out: Dict[str, Any] = {}

            for sc in scenarios:
                sc_name = sc.get("name") or "scenario"
                selections = sc.get("selections") or []

                try:
                    # limpa e aplica seleções do cenário
                    engine_client.apply_selections(selections, clear_first=True)
                    scenarios_out[sc_name] = _capture_objects_current_state(
                        objects=objects,
                        engine_client=engine_client,
                    )
                except Exception as exc:
                    logger.exception("Falha ao capturar cenário '%s' do painel %s: %s", sc_name, panel_id, exc)
                    scenarios_out[sc_name] = {}

            result["scenarios"] = scenarios_out

        # (se você quiser manter compatibilidade com seu retorno atual:
        # quando NÃO incluir baseline, você pode retornar direto "scenarios_out"
        # mas hoje eu recomendo manter estruturado.)

    finally:
        engine_client.close()

    return result
