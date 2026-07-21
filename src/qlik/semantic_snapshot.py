from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Callable, Optional, Tuple

import pandas as pd
from sqlalchemy.orm import Session

from qlik.engine_client import QlikEngineClient
from qlik.panel_metrics_config import get_panel_config
from utils.database import get_session

logger = logging.getLogger("qlik.semantic_snapshot")

MONTH_SHORT_PT = {
    1: "Jan",
    2: "Fev",
    3: "Mar",
    4: "Abr",
    5: "Mai",
    6: "Jun",
    7: "Jul",
    8: "Ago",
    9: "Set",
    10: "Out",
    11: "Nov",
    12: "Dez",
}

MONTH_NAME_PT = {
    1: "Janeiro",
    2: "Fevereiro",
    3: "Março",
    4: "Abril",
    5: "Maio",
    6: "Junho",
    7: "Julho",
    8: "Agosto",
    9: "Setembro",
    10: "Outubro",
    11: "Novembro",
    12: "Dezembro",
}

TOKEN_ALIASES = {
    "**CURRENT_YEAR**": lambda now: str(now.year),
    "**CURRENT\\_YEAR**": lambda now: str(now.year),
    "**CURRENT_MONTH_SHORT**": lambda now: MONTH_SHORT_PT[now.month],
    "**CURRENT\\_MONTH\\_SHORT**": lambda now: MONTH_SHORT_PT[now.month],
    "**CURRENT_MONTH_NAME**": lambda now: MONTH_NAME_PT[now.month],
    "**CURRENT\\_MONTH\\_NAME**": lambda now: MONTH_NAME_PT[now.month],
    "**PREVIOUS_YEAR**": lambda now: str((now.replace(day=1) - timedelta(days=1)).year),
    "**PREVIOUS\\_YEAR**": lambda now: str((now.replace(day=1) - timedelta(days=1)).year),
    "**PREVIOUS_MONTH_SHORT**": lambda now: MONTH_SHORT_PT[(now.replace(day=1) - timedelta(days=1)).month],
    "**PREVIOUS\\_MONTH\\_SHORT**": lambda now: MONTH_SHORT_PT[(now.replace(day=1) - timedelta(days=1)).month],
    "**PREVIOUS_MONTH_NAME**": lambda now: MONTH_NAME_PT[(now.replace(day=1) - timedelta(days=1)).month],
    "**PREVIOUS\\_MONTH\\_NAME**": lambda now: MONTH_NAME_PT[(now.replace(day=1) - timedelta(days=1)).month],
}

KPI_TYPES = {"kpi"}
HYPERCUBE_TYPES = {
    "hypercube",
    "table",
    "straight-table",
    "pivot-table",
    "pivot",
    "barchart",
    "linechart",
    "piechart",
    "scatterplot",
    "combochart",
    "treemap",
    "map",
    "gauge",
    "histogram",
    "distributionplot",
    "funnelchart",
    "waterfallchart",
}


def _safe_serialize_df(df: pd.DataFrame, limit: int = 200) -> List[Dict[str, Any]]:
    limited = df.head(limit)
    return limited.to_dict(orient="records")


def resolve_dynamic_filter_tokens(value: Any, *, now: datetime | None = None) -> Any:
    """Resolve tokens dinâmicos em filter_config mantendo JSON fixo compatível."""
    now = now or datetime.now()
    if isinstance(value, str):
        return TOKEN_ALIASES.get(value, lambda _now: value)(now)
    if isinstance(value, list):
        return [resolve_dynamic_filter_tokens(item, now=now) for item in value]
    if isinstance(value, dict):
        return {key: resolve_dynamic_filter_tokens(item, now=now) for key, item in value.items()}
    return value


def _capture_objects_current_state(
    *,
    objects: List[Dict[str, Any]],
    engine_client: QlikEngineClient,
    expected_filter_fields: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Captura o snapshot no estado atual do app (seleções atuais já aplicadas).
    Retorna dict {metric_name: {"type": ..., ...}}.
    """
    snapshot: Dict[str, Any] = {}

    for entry in objects:
        name = entry.get("name") or entry.get("id") or entry.get("expression")
        configured_type = (entry.get("type") or "").lower()
        obj_id = entry.get("id")

        if not name or not obj_id:
            logger.info(
                "Objeto semantico ignorado por configuracao incompleta name=%s object_id=%s configured_type=%s",
                name,
                obj_id,
                configured_type or "-",
            )
            continue

        try:
            layout = engine_client.get_object_layout(obj_id)
            actual_type = ((layout.get("qInfo") or {}).get("qType") or "").lower()
            has_hypercube = isinstance(layout.get("qHyperCube"), dict)

            logger.info(
                "Capturando objeto semantico object_id=%s configured_type=%s object_type=%s has_hypercube=%s",
                obj_id,
                configured_type or "-",
                actual_type or "-",
                has_hypercube,
            )
            try:
                engine_client.log_object_selection_diagnostics(
                    obj_id,
                    expected_filter_fields=expected_filter_fields,
                )
            except Exception as diag_exc:
                logger.warning(
                    "Falha ao gerar diagnostico do objeto object_id=%s: %s",
                    obj_id,
                    diag_exc,
                )

            semantic_kind = ""
            if configured_type == "expression":
                semantic_kind = "expression"
            elif configured_type in KPI_TYPES or actual_type in KPI_TYPES:
                semantic_kind = "kpi"
            elif configured_type in HYPERCUBE_TYPES or actual_type in HYPERCUBE_TYPES or has_hypercube:
                semantic_kind = "hypercube"

            if semantic_kind == "expression":
                val = engine_client.evaluate_ex(obj_id)
                snapshot[name] = {"type": "expression", "value": val}

            elif semantic_kind == "kpi":
                snapshot[name] = {"type": "kpi", "value": engine_client.get_kpi_value(obj_id)}

            elif semantic_kind == "hypercube":
                extracted = engine_client.get_hypercube_data(obj_id)
                snapshot[name] = extracted
                logger.info(
                    "Hypercube extraido com sucesso object_id=%s object_type=%s rows=%s dimensions=%s measures=%s",
                    obj_id,
                    extracted.get("object_type") or actual_type or configured_type or "-",
                    len(extracted.get("rows") or []),
                    len(extracted.get("dimensions") or []),
                    len(extracted.get("measures") or []),
                )

            else:
                logger.info(
                    "Objeto semantico ignorado object_id=%s configured_type=%s object_type=%s motivo=%s",
                    obj_id,
                    configured_type or "-",
                    actual_type or "-",
                    "tipo_nao_suportado",
                )
                continue

        except Exception as exc:  # integrações externas
            logger.warning(
                "Falha ao capturar objeto semantico name=%s object_id=%s configured_type=%s: %s",
                name,
                obj_id,
                configured_type or "-",
                exc,
            )

    return snapshot


def _count_hypercube_rows(snapshot: Dict[str, Any]) -> int:
    total = 0
    for item in snapshot.values():
        if isinstance(item, dict) and isinstance(item.get("rows"), list):
            total += len(item.get("rows") or [])
    return total


def _merge_selections(base_selections: List[Dict[str, Any]], extra_selections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    merged: List[Dict[str, Any]] = []
    field_to_index: Dict[str, int] = {}

    for selection in list(base_selections or []) + list(extra_selections or []):
        if not isinstance(selection, dict):
            continue
        field = str(selection.get("field") or "").strip()
        values = selection.get("values")
        if not field or not isinstance(values, list) or not values:
            continue
        normalized = {"field": field, "values": values}
        if field in field_to_index:
            merged[field_to_index[field]] = normalized
        else:
            field_to_index[field] = len(merged)
            merged.append(normalized)

    return merged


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
        raise

    app_id = cfg.get("app_id")
    objects = cfg.get("objects") or []
    baseline_selections = resolve_dynamic_filter_tokens(cfg.get("selections") or [])
    scenarios = resolve_dynamic_filter_tokens(cfg.get("scenarios") or [])

    if not app_id:
        logger.warning("Painel %s sem qlik_app_id (app_id vazio).", panel_id)
        return {}

    # 2) Abre app uma vez
    try:
        engine_client.open_doc(app_id)
        diagnostics = getattr(engine_client, "log_field_name_diagnostics", None)
        if callable(diagnostics):
            diagnostics(["Projeto", "Ano Reportado", "Mês Reportado"])
    except Exception as exc:
        logger.exception("Falha ao abrir app %s do painel %s: %s", app_id, panel_id, exc)
        engine_client.close()
        raise

    result: Dict[str, Any] = {}

    try:
        # 3) baseline (sem filtro)
        if include_baseline:
            try:
                if clear_before_baseline:
                    engine_client.clear_all()
                if baseline_selections:
                    logger.info(
                        "Aplicando selecoes base do painel panel_id=%s total=%s",
                        panel_id,
                        len(baseline_selections),
                    )
                    engine_client.apply_selections(
                        baseline_selections,
                        clear_first=not clear_before_baseline,
                        validate_activation=True,
                    )
                result["baseline"] = _capture_objects_current_state(
                    objects=objects,
                    engine_client=engine_client,
                    expected_filter_fields=[
                        str(item.get("field")).strip()
                        for item in baseline_selections
                        if isinstance(item, dict) and str(item.get("field") or "").strip()
                    ],
                )
                logger.info(
                    "Baseline capturado panel_id=%s hypercube_rows=%s filtros_base=%s",
                    panel_id,
                    _count_hypercube_rows(result["baseline"]),
                    len(baseline_selections),
                )
            except Exception as exc:
                logger.exception("Falha ao capturar baseline do painel %s: %s", panel_id, exc)
                if baseline_selections:
                    raise
                result["baseline"] = {}

        # 4) cenários (com filtro)
        if include_scenarios and scenarios:
            scenarios_out: Dict[str, Any] = {}

            for sc in scenarios:
                sc_name = sc.get("name") or "scenario"
                selections = _merge_selections(baseline_selections, sc.get("selections") or [])

                try:
                    logger.info(
                        "Aplicando selecoes do cenario panel_id=%s scenario=%s total=%s",
                        panel_id,
                        sc_name,
                        len(selections),
                    )
                    # limpa e aplica seleções do cenário
                    engine_client.apply_selections(
                        selections,
                        clear_first=True,
                        validate_activation=True,
                    )
                    scenarios_out[sc_name] = _capture_objects_current_state(
                        objects=objects,
                        engine_client=engine_client,
                        expected_filter_fields=[
                            str(item.get("field")).strip()
                            for item in selections
                            if isinstance(item, dict) and str(item.get("field") or "").strip()
                        ],
                    )
                    logger.info(
                        "Cenario capturado panel_id=%s scenario=%s hypercube_rows=%s",
                        panel_id,
                        sc_name,
                        _count_hypercube_rows(scenarios_out[sc_name]),
                    )
                except Exception as exc:
                    logger.exception("Falha ao capturar cenário '%s' do painel %s: %s", sc_name, panel_id, exc)
                    if selections:
                        raise
                    scenarios_out[sc_name] = {}

            result["scenarios"] = scenarios_out

        # (se você quiser manter compatibilidade com seu retorno atual:
        # quando NÃO incluir baseline, você pode retornar direto "scenarios_out"
        # mas hoje eu recomendo manter estruturado.)

    finally:
        engine_client.close()

    return result
