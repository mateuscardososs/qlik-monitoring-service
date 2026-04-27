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
    monkeypatch.setattr(
        client,
        "get_current_selections",
        lambda: [{"field": "Projeto", "selected_count": 2, "selected_text": "A, B"}],
    )

    def fake_send_request(method, params=None, *, handle=None):
        calls.append((method, params, handle))
        if method == "CreateSessionObject":
            assert params["qProp"]["qInfo"]["qType"] == "filter-list"
            assert params["qProp"]["qListObjectDef"]["qDef"]["qFieldDefs"] == ["Projeto"]
            assert params["qProp"]["qListObjectDef"]["qInitialDataFetch"][0]["qHeight"] == 1000
            return {"qReturn": {"qHandle": 99}}
        if method == "GetLayout" and handle == 99:
            return {
                "qLayout": {
                    "qInfo": {"qId": "session-list-1"},
                    "qListObject": {
                        "qDataPages": [
                            {
                                "qMatrix": [
                                    [{"qText": "[IN] - Acao de Contorno", "qElemNumber": 10, "qState": "O"}],
                                    [{"qText": "[IN] - Demandas Planejadas", "qElemNumber": 11, "qState": "O"}],
                                ]
                            }
                        ]
                    },
                }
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


def test_apply_selections_raises_if_field_not_active_and_runs_legacy_diagnostics(monkeypatch):
    client = _build_client()
    calls: list[str] = []

    monkeypatch.setattr(client, "_log_selection_diagnostics_after_filter", lambda *args, **kwargs: None)
    monkeypatch.setattr(client, "get_current_selections", lambda: [])

    def fake_send_request(method, params=None, *, handle=None):
        calls.append(method)
        if method == "CreateSessionObject":
            return {"qReturn": {"qHandle": 50}}
        if method == "GetLayout" and handle == 50:
            return {
                "qLayout": {
                    "qInfo": {"qId": "session-list-2"},
                    "qListObject": {
                        "qDataPages": [
                            {
                                "qMatrix": [
                                    [{"qText": "2026", "qElemNumber": 3, "qState": "O"}],
                                ]
                            }
                        ]
                    },
                }
            }
        if method == "SelectListObjectValues" and handle == 50:
            return {"qSuccess": True}
        if method == "DestroySessionObject":
            return {}
        if method == "GetField":
            return {"qReturn": {"qHandle": 77}}
        if method == "SelectValues" and handle == 77:
            return {"qReturn": True}
        raise AssertionError(f"Unexpected request: {method}")

    monkeypatch.setattr(client, "_send_request", fake_send_request)

    with pytest.raises(RuntimeError, match="Ano Reportado"):
        client.apply_selections(
            [{"field": "Ano Reportado", "values": ["2026"]}],
            clear_first=False,
            state_name="$",
        )

    assert "CreateSessionObject" in calls
    assert "SelectListObjectValues" in calls
    assert "GetField" in calls
    assert "SelectValues" in calls
