from __future__ import annotations

import pytest

from qlik.engine_client import QlikEngineClient, QlikEngineSettings


def _build_client() -> QlikEngineClient:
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
    client._doc_handle = 1  # noqa: SLF001 - test setup
    return client


def test_apply_selections_uses_list_object_and_validates_activation(monkeypatch):
    client = _build_client()
    calls: list[tuple[str, object, int | None]] = []

    monkeypatch.setattr(client, "_log_selection_diagnostics_after_filter", lambda *args, **kwargs: None)
    monkeypatch.setattr(client, "get_final_selection_state", lambda selections: [{"field": "Projeto", "active": True}])

    def fake_send_request(method, params=None, *, handle=None):
        calls.append((method, params, handle))
        if method == "CreateSessionObject":
            assert params["qProp"]["qInfo"]["qType"] == "filter-list"
            assert params["qProp"]["qListObjectDef"]["qDef"]["qFieldDefs"] == ["Projeto"]
            assert params["qProp"]["qListObjectDef"]["qInitialDataFetch"][0]["qHeight"] == 1
            return {"qReturn": {"qHandle": 99}}
        if method == "GetLayout" and handle == 99:
            return {
                "qLayout": {
                    "qInfo": {"qId": "session-list-1"},
                    "qListObject": {"qSize": {"qcy": 2}},
                }
            }
        if method == "GetListObjectData" and handle == 99:
            return {
                "qDataPages": [{"qMatrix": [
                    [{"qText": "[IN] - Acao de Contorno", "qElemNumber": 10, "qState": "O"}],
                    [{"qText": "[IN] - Demandas Planejadas", "qElemNumber": 11, "qState": "O"}],
                ]}]
            }
        if method == "SelectListObjectValues" and handle == 99:
            assert params["qPath"] == "/qListObjectDef"
            assert params["qValues"] == [10, 11]
            return {"qSuccess": True}
        if method == "DestroySessionObject":
            assert params["qId"] == "session-list-1"
            return {}
        raise AssertionError(f"Unexpected request: {method}")

    monkeypatch.setattr(client, "_send_request", fake_send_request)

    client.apply_selections(
        [{"field": "Projeto", "values": ["[IN] - Acao de Contorno", "[IN] - Demandas Planejadas"]}],
        clear_first=False,
        state_name="$",
    )

    assert any(item[0] == "CreateSessionObject" for item in calls)
    assert any(item[0] == "SelectListObjectValues" for item in calls)
    assert any(item[0] == "DestroySessionObject" for item in calls)


def test_apply_selections_rejects_partial_value_match_without_mutating_fallback(monkeypatch):
    client = _build_client()
    calls: list[str] = []

    monkeypatch.setattr(client, "_log_selection_diagnostics_after_filter", lambda *args, **kwargs: None)

    def fake_send_request(method, params=None, *, handle=None):
        calls.append(method)
        if method == "CreateSessionObject":
            return {"qReturn": {"qHandle": 50}}
        if method == "GetLayout" and handle == 50:
            return {
                "qLayout": {
                        "qInfo": {"qId": "session-list-2"},
                        "qListObject": {"qSize": {"qcy": 1}},
                    }
                }
        if method == "GetListObjectData" and handle == 50:
            return {"qDataPages": [{"qMatrix": [[{"qText": "2026", "qNum": 2026, "qElemNumber": 3, "qState": "O"}]]}]}
        if method == "SelectListObjectValues" and handle == 50:
            return {"qSuccess": True}
        if method == "DestroySessionObject":
            return {}
        raise AssertionError(f"Unexpected request: {method}")

    monkeypatch.setattr(client, "_send_request", fake_send_request)

    with pytest.raises(RuntimeError, match="Ano Reportado"):
        client.apply_selections(
            [{"field": "Ano Reportado", "values": ["2026", "2025"]}],
            clear_first=False,
            state_name="$",
        )

    assert "CreateSessionObject" in calls
    assert "GetListObjectData" in calls
    assert "SelectListObjectValues" not in calls
    assert "GetField" not in calls
    assert "SelectValues" not in calls


def test_apply_selections_clears_once_and_validates_all_fields_at_the_end(monkeypatch):
    client = _build_client()
    applied: list[tuple[str, list[object]]] = []
    clear_calls: list[bool] = []

    monkeypatch.setattr(client, "clear_all", lambda: clear_calls.append(True))
    monkeypatch.setattr(client, "_log_selection_diagnostics_after_filter", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        client,
        "_apply_selection_via_list_object",
        lambda *, field, values, state_name: applied.append((field, values)) or {"qSuccess": True},
    )
    monkeypatch.setattr(
        client,
        "get_final_selection_state",
        lambda selections: [{"field": item["field"], "active": True} for item in selections],
    )

    state = client.apply_selections(
        [
            {"field": "Projeto", "values": ["Projeto A", "Projeto B"]},
            {"field": "Ano", "values": [2026]},
            {"field": "Mês", "values": [7]},
        ],
        clear_first=True,
    )

    assert clear_calls == [True]
    assert applied == [
        ("Projeto", ["Projeto A", "Projeto B"]),
        ("Ano", [2026]),
        ("Mês", [7]),
    ]
    assert [item["field"] for item in state] == ["Projeto", "Ano", "Mês"]


def test_dual_numeric_value_matches_qnum():
    client = _build_client()

    assert client._selection_value_matches_cell(7, {"qText": "Jul", "qNum": 7}) is True
    assert client._selection_value_matches_cell("2026", {"qText": "2026", "qNum": 2026}) is True
    assert client._selection_value_matches_cell(8, {"qText": "Jul", "qNum": 7}) is False
