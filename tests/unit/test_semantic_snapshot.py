from __future__ import annotations

from datetime import datetime

from qlik.semantic_snapshot import capture_semantic_snapshot, resolve_dynamic_filter_tokens
from utils.database import Panel, PanelObject, get_session


class FakeEngineClient:
    def __init__(self) -> None:
        self.opened_apps: list[str] = []
        self.clear_all_calls = 0
        self.closed = False
        self.kpi_calls: list[str] = []
        self.hypercube_calls: list[str] = []
        self.applied_selections: list[dict[str, object]] = []
        self.layouts = {
            "kpi-1": {"qInfo": {"qType": "kpi"}, "qHyperCube": {"qSize": {"qcx": 1, "qcy": 1}}},
            "tbl-1": {"qInfo": {"qType": "pivot-table"}, "qHyperCube": {"qSize": {"qcx": 2, "qcy": 2}}},
        }

    def open_doc(self, app_id: str) -> None:
        self.opened_apps.append(app_id)

    def clear_all(self) -> None:
        self.clear_all_calls += 1

    def apply_selections(self, selections, *, clear_first: bool = False, validate_activation: bool = True) -> None:
        self.applied_selections.append({"clear_first": clear_first, "selections": selections})
        return None

    def close(self) -> None:
        self.closed = True

    def get_object_layout(self, object_id: str):
        return self.layouts[object_id]

    def get_kpi_value(self, object_id: str):
        self.kpi_calls.append(object_id)
        return {"id": object_id, "qText": "150", "qNum": 150}

    def get_hypercube_data(self, object_id: str):
        self.hypercube_calls.append(object_id)
        return {
            "id": object_id,
            "type": "hypercube",
            "object_type": "pivot-table",
            "title": "Detalhe",
            "dimensions": [{"index": 0, "title": "Produto", "field_defs": ["Produto"], "tags": []}],
            "measures": [{"index": 0, "title": "Receita", "expression": "Sum(Receita)", "label_expression": None, "tags": []}],
            "q_size": {"qcx": 2, "qcy": 2},
            "data_pages": [],
            "data_matrix": [
                [{"text": "A", "num": None, "state": "L", "elem_number": 0}, {"text": "100", "num": 100, "state": "L", "elem_number": -1}],
                [{"text": "B", "num": None, "state": "L", "elem_number": 1}, {"text": "50", "num": 50, "state": "L", "elem_number": -1}],
            ],
            "rows": [
                {"Produto": {"text": "A", "num": None, "state": "L", "elem_number": 0}, "Receita": {"text": "100", "num": 100, "state": "L", "elem_number": -1}},
                {"Produto": {"text": "B", "num": None, "state": "L", "elem_number": 1}, "Receita": {"text": "50", "num": 50, "state": "L", "elem_number": -1}},
            ],
        }


def test_capture_semantic_snapshot_supports_kpi_and_hypercube_types(test_env):
    session = get_session()
    try:
        panel = Panel(name="Painel Teste", file_name="Painel.qvf", qlik_app_id="app-123")
        session.add(panel)
        session.flush()

        session.add_all(
            [
                PanelObject(panel_id=panel.id, object_id="kpi-1", object_type="kpi", name="Receita", position=1),
                PanelObject(panel_id=panel.id, object_id="tbl-1", object_type="pivot-table", name="Detalhe", position=2),
            ]
        )
        session.commit()
    finally:
        session.close()

    engine = FakeEngineClient()

    result = capture_semantic_snapshot(
        panel_id=panel.id,
        engine_client=engine,
        session_factory=get_session,
    )

    baseline = result["baseline"]

    assert engine.opened_apps == ["app-123"]
    assert engine.clear_all_calls == 1
    assert engine.closed is True

    assert baseline["Receita"] == {"type": "kpi", "value": {"id": "kpi-1", "qText": "150", "qNum": 150}}
    assert baseline["Detalhe"]["type"] == "hypercube"
    assert baseline["Detalhe"]["object_type"] == "pivot-table"
    assert baseline["Detalhe"]["dimensions"][0]["title"] == "Produto"
    assert baseline["Detalhe"]["measures"][0]["title"] == "Receita"
    assert len(baseline["Detalhe"]["rows"]) == 2
    assert baseline["Detalhe"]["rows"][0]["Produto"]["text"] == "A"
    assert baseline["Detalhe"]["rows"][0]["Receita"]["num"] == 100
    assert engine.kpi_calls == ["kpi-1"]
    assert engine.hypercube_calls == ["tbl-1"]


def test_capture_semantic_snapshot_applies_panel_and_scenario_filters(test_env):
    session = get_session()
    try:
        panel = Panel(
            name="Painel Filtrado",
            file_name="PainelFiltrado.qvf",
            qlik_app_id="app-456",
            filter_config={
                "selections": [
                    {"field": "Projeto", "values": ["[IN] - Ação de Contorno", "[IN] - Demandas Planejadas"]},
                    {"field": "Ano Reportado", "values": ["2026"]},
                ],
                "scenarios": [
                    {
                        "name": "Abril",
                        "selections": [
                            {"field": "Mês Reportado", "values": ["4"]},
                        ],
                    }
                ],
            },
        )
        session.add(panel)
        session.flush()

        session.add_all(
            [
                PanelObject(panel_id=panel.id, object_id="kpi-1", object_type="kpi", name="Receita", position=1),
                PanelObject(panel_id=panel.id, object_id="tbl-1", object_type="pivot-table", name="Detalhe", position=2),
            ]
        )
        session.commit()
    finally:
        session.close()

    engine = FakeEngineClient()

    result = capture_semantic_snapshot(
        panel_id=panel.id,
        engine_client=engine,
        session_factory=get_session,
    )

    assert "baseline" in result
    assert "scenarios" in result
    assert "Abril" in result["scenarios"]
    assert engine.clear_all_calls == 1
    assert engine.applied_selections == [
        {
            "clear_first": False,
            "selections": [
                {"field": "Projeto", "values": ["[IN] - Ação de Contorno", "[IN] - Demandas Planejadas"]},
                {"field": "Ano Reportado", "values": ["2026"]},
            ],
        },
        {
            "clear_first": True,
            "selections": [
                {"field": "Projeto", "values": ["[IN] - Ação de Contorno", "[IN] - Demandas Planejadas"]},
                {"field": "Ano Reportado", "values": ["2026"]},
                {"field": "Mês Reportado", "values": ["4"]},
            ],
        },
    ]


def test_resolve_dynamic_filter_tokens_keeps_fixed_values_and_replaces_date_tokens():
    value = {
        "selections": [
            {"field": "Ano Reportado", "values": ["**CURRENT_YEAR**", "fixo"]},
            {"field": "Mês Reportado", "values": ["**CURRENT_MONTH_SHORT**", "**CURRENT_MONTH_NAME**"]},
        ],
        "scenarios": [
            {"name": "Atual", "selections": [{"field": "Ano", "values": ["**CURRENT\\_YEAR**"]}]}
        ],
    }

    resolved = resolve_dynamic_filter_tokens(value, now=datetime(2026, 7, 14))

    assert resolved["selections"][0]["values"] == ["2026", "fixo"]
    assert resolved["selections"][1]["values"] == ["Jul", "Julho"]
    assert resolved["scenarios"][0]["selections"][0]["values"] == ["2026"]


def test_resolve_previous_period_tokens_across_year_boundary():
    resolved = resolve_dynamic_filter_tokens(
        {
            "selections": [
                {"field": "Ano", "values": ["**PREVIOUS_YEAR**"]},
                {
                    "field": "Mes",
                    "values": ["**PREVIOUS_MONTH_SHORT**", "**PREVIOUS_MONTH_NAME**"],
                },
            ]
        },
        now=datetime(2026, 1, 5),
    )

    assert resolved["selections"][0]["values"] == ["2025"]
    assert resolved["selections"][1]["values"] == ["Dez", "Dezembro"]
