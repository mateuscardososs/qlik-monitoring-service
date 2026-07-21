from __future__ import annotations

from typing import Any

from qlik.engine_client import QlikEngineClient, QlikEngineSettings
from qlik.filter_diagnostics import diagnose_filters


def _client() -> QlikEngineClient:
    client = QlikEngineClient(
        QlikEngineSettings(
            host="localhost",
            port=4747,
            secure=True,
            user_directory=None,
            user_id=None,
            client_cert=None,
            client_key=None,
            root_ca=None,
            verify=False,
            xrfkey=None,
        )
    )
    client._doc_handle = 1  # noqa: SLF001 - isolated QIX protocol test
    return client


def test_engine_lists_field_metadata_and_searches_real_values(monkeypatch):
    client = _client()
    calls: list[str] = []

    def fake_send_request(method, params=None, *, handle=None):
        calls.append(method)
        if method == "GetTablesAndKeys":
            return {
                "qtr": [
                    {
                        "qName": "Projetos",
                        "qFields": [
                            {"qName": "Projeto", "qTags": ["$text"], "qCardinal": 2},
                            {"qName": "Ano", "qTags": ["$numeric", "$integer"]},
                        ],
                    }
                ]
            }
        if method == "CreateSessionObject":
            assert params["qProp"]["qListObjectDef"]["qDef"]["qFieldDefs"] == ["Projeto"]
            return {"qReturn": {"qHandle": 20}}
        if method == "GetLayout":
            return {"qLayout": {"qInfo": {"qId": "field-values-1"}, "qListObject": {"qSize": {"qcy": 2}}}}
        if method == "GetListObjectData":
            return {
                "qDataPages": [
                    {
                        "qMatrix": [
                            [{"qText": "[DDI] - Ações de Contorno", "qElemNumber": 1, "qState": "O"}],
                            [{"qText": "[IN]- Demandas Planejadas", "qElemNumber": 2, "qState": "O"}],
                        ]
                    }
                ]
            }
        if method == "DestroySessionObject":
            assert params["qId"] == "field-values-1"
            return {}
        raise AssertionError(f"Unexpected request: {method}")

    monkeypatch.setattr(client, "_send_request", fake_send_request)

    fields = client.get_available_fields()
    values = client.get_field_values("Projeto", search="Contorno")

    assert fields[0]["name"] == "Ano"
    assert fields[1] == {
        "name": "Projeto",
        "distinct_count": 2,
        "tags": ["$text"],
        "type": "text",
        "tables": ["Projetos"],
        "technical_name": "Projeto",
        "display_name": "Projeto",
    }
    assert [item["text"] for item in values["values"]] == ["[DDI] - Ações de Contorno"]
    assert "GetListObjectData" in calls
    assert "DestroySessionObject" in calls


class FakeDiagnosticEngine:
    def __init__(self, available_values: list[str]) -> None:
        self.available_values = available_values
        self.applied: list[dict[str, Any]] = []
        self.clear_calls = 0
        self.closed = False

    def open_doc(self, app_id: str) -> None:
        assert app_id == "app-pmo"

    def get_available_fields(self):
        return [{"name": "Projeto", "distinct_count": len(self.available_values), "tags": ["$text"]}]

    def get_field_values(self, field_name: str, *, limit: int, search: str):
        matches = [value for value in self.available_values if search.casefold() in value.casefold()][:limit]
        return {"field": field_name, "values": [{"text": value} for value in matches]}

    def clear_all(self) -> None:
        self.clear_calls += 1

    def apply_selections(self, selections, *, validate_activation: bool = True):
        self.applied.extend(selections)
        return [
            {
                "field": selection["field"],
                "requested_values": selection["values"],
                "selected_values": [
                    {"requested": value, "text": value, "num": None, "state": "S"}
                    for value in selection["values"]
                ],
                "inactive_values": [],
                "active": True,
                "selection_summary": None,
            }
            for selection in selections
        ]

    def close(self) -> None:
        self.closed = True


def test_diagnose_filters_reports_missing_value_with_real_suggestions():
    engine = FakeDiagnosticEngine(["[DDI] - Ações de Contorno", "[IN]- Demandas Planejadas"])

    result = diagnose_filters(
        engine_client=engine,
        app_id="app-pmo",
        filter_config={
            "selections": [{"field": "Projeto", "values": ["[IN]- Ação de Contorno"]}],
            "scenarios": [],
        },
        objects=[{"id": "kpi-1", "name": "Horas", "type": "kpi"}],
    )

    assert result["status"] == "invalid"
    assert result["message"] == "Valor não encontrado em Projeto: [IN]- Ação de Contorno"
    assert result["values_not_found"][0]["suggestions"] == ["[DDI] - Ações de Contorno"]
    assert result["selections_applied"] == []
    assert engine.clear_calls == 0
    assert engine.closed is True


def test_diagnose_filters_applies_exact_value_and_classifies_objects(monkeypatch):
    engine = FakeDiagnosticEngine(["[IN]- Demandas Planejadas"])
    monkeypatch.setattr(
        "qlik.filter_diagnostics._capture_objects_current_state",
        lambda **_kwargs: {
            "Horas": {"type": "kpi", "value": {"qText": "12", "qNum": 12}},
            "Detalhe": {"type": "hypercube", "rows": []},
        },
    )

    result = diagnose_filters(
        engine_client=engine,
        app_id="app-pmo",
        filter_config={
            "selections": [{"field": "Projeto", "values": ["[IN]- Demandas Planejadas"]}],
            "scenarios": [],
        },
        objects=[
            {"id": "kpi-1", "name": "Horas", "type": "kpi"},
            {"id": "table-1", "name": "Detalhe", "type": "table"},
        ],
    )

    assert result["status"] == "ok"
    assert result["selections_applied"] == [
        {"context": "Filtro principal", "field": "Projeto", "values": ["[IN]- Demandas Planejadas"]}
    ]
    assert [item["name"] for item in result["objects_with_data"]] == ["Horas"]
    assert [item["name"] for item in result["objects_empty"]] == ["Detalhe"]
    assert result["final_active_selections"][0]["active"] is True
    assert engine.closed is True
