from __future__ import annotations

from api.webhook import WebhookPayload, _extract_object_rows, _render_objects_table_simple
from configs.settings import load_settings


def test_extract_object_rows_renders_hypercube_preview(test_env, monkeypatch):
    settings = load_settings()

    monkeypatch.setattr("api.webhook._load_filter_config", lambda panel_id, settings: {})
    monkeypatch.setattr(
        "api.webhook._load_config_objects",
        lambda panel_id, settings: [
            {"id": "kpi-1", "type": "kpi", "name": "Receita"},
            {"id": "JQEwDK", "type": "pivot-table", "name": "Detalhe por produto"},
        ],
    )

    payload = WebhookPayload(
        panel={"id": 1, "name": "Painel", "file_name": "Painel.qvf", "hash": "abc123"},
        triggered_at="2026-04-23T12:00:00Z",
        hash="abc123",
        sha256="abc123",
        diff={},
        semantic_snapshot={
            "baseline": {
                "Receita": {"type": "kpi", "value": {"qText": "150", "qNum": 150}},
                "Detalhe por produto": {
                    "id": "JQEwDK",
                    "type": "hypercube",
                    "object_type": "pivot-table",
                    "dimensions": [{"title": "Produto"}, {"title": "Categoria"}],
                    "measures": [{"title": "Receita"}],
                    "rows": [
                        {
                            "Produto": {"text": "Notebook"},
                            "Categoria": {"text": "Eletronicos"},
                            "Receita": {"text": "100", "num": 100},
                        },
                        {
                            "Produto": {"text": "Mouse"},
                            "Categoria": {"text": "Perifericos"},
                            "Receita": {"text": "50", "num": 50},
                        },
                    ],
                },
            }
        },
        semantic_diff=[],
        authorized_contacts=[],
    )

    rows = _extract_object_rows(payload, settings)

    assert rows[0]["title"] == "Receita"
    assert rows[0]["value"] == "150"

    table_row = rows[1]
    assert table_row["title"] == "Detalhe por produto"
    assert table_row["expression"] == "pivot-table"
    assert "Leitura tabular capturada" in table_row["value"]
    assert "Tipo: pivot-table" in table_row["value"]
    assert "Linhas: 2" in table_row["value"]
    assert "Dimensoes: Produto, Categoria" in table_row["value"]
    assert "Medidas: Receita" in table_row["value"]
    assert "1. Produto=Notebook | Categoria=Eletronicos | Receita=100" in table_row["value"]
    assert "Sem leitura" not in table_row["value"]


def test_extract_object_rows_ignores_baseline_container_and_finds_nested_hypercube(test_env, monkeypatch):
    settings = load_settings()

    monkeypatch.setattr("api.webhook._load_filter_config", lambda panel_id, settings: {})
    monkeypatch.setattr(
        "api.webhook._load_config_objects",
        lambda panel_id, settings: [
            {"id": "kpi-1", "type": "kpi", "name": "horas reportadas"},
            {"id": "JQEwDK", "type": "pivot-table", "name": "containes horas"},
        ],
    )

    payload = WebhookPayload(
        panel={"id": 1, "name": "Painel", "file_name": "Painel.qvf", "hash": "abc123"},
        triggered_at="2026-04-23T12:00:00Z",
        hash="abc123",
        sha256="abc123",
        diff={},
        semantic_snapshot={
            "baseline": {
                "horas reportadas": {"type": "kpi", "value": {"qText": "150", "qNum": 150}},
                "JQEwDK": {
                    "id": "JQEwDK",
                    "type": "hypercube",
                    "object_type": "pivot-table",
                    "title": "containes horas",
                    "dimensions": [{"title": "Projeto"}],
                    "measures": [{"title": "Horas"}],
                    "rows": [
                        {"Projeto": {"text": "[IN] - Acao de Contorno"}, "Horas": {"text": "12", "num": 12}},
                        {"Projeto": {"text": "[IN] - Demandas Planejadas"}, "Horas": {"text": "8", "num": 8}},
                    ],
                },
            }
        },
        semantic_diff=[],
        authorized_contacts=[],
    )

    rows = _extract_object_rows(payload, settings)

    titles = [row["title"] for row in rows]
    assert "baseline" not in titles
    assert titles == ["horas reportadas", "containes horas"]
    assert rows[0]["value"] == "150"
    assert "Leitura tabular capturada" in rows[1]["value"]
    assert "Linhas: 2" in rows[1]["value"]
    assert "Projeto=[IN] - Acao de Contorno | Horas=12" in rows[1]["value"]
    assert rows[1]["value"] != "Sem leitura"


def test_render_objects_table_simple_supports_multiline_values():
    html = _render_objects_table_simple(
        [
            {
                "id": "JQEwDK",
                "title": "Detalhe por produto",
                "expression": "pivot-table",
                "value": "Leitura tabular capturada\nTipo: pivot-table\nLinhas: 2",
            }
        ]
    )

    assert "Detalhe por produto" in html
    assert "Leitura tabular capturada<br>Tipo: pivot-table<br>Linhas: 2" in html
    assert "white-space:pre-wrap" in html


def test_render_objects_table_simple_renders_pivot_html_preview():
    html = _render_objects_table_simple(
        [
            {
                "id": "JQEwDK",
                "title": "containes horas",
                "expression": "pivot-table",
                "value": "Leitura tabular capturada",
                "value_html": (
                    "<table><thead><tr><th>Projeto</th><th>Totais</th><th>Ana</th></tr></thead>"
                    "<tbody><tr><td>Totais</td><td>228:15</td><td>37:55</td></tr>"
                    "<tr><td>[IN] - Acao de Contorno</td><td>02:30</td><td>02:30</td></tr></tbody></table>"
                ),
            }
        ]
    )

    assert "containes horas" in html
    assert "<th>Projeto</th>" in html
    assert "<th>Totais</th>" in html
    assert "<th>Ana</th>" in html
    assert "228:15" in html
    assert "[IN] - Acao de Contorno" in html
    assert "column_4" not in html
