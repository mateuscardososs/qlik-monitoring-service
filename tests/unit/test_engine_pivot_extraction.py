from __future__ import annotations

from qlik.engine_client import QlikEngineClient, QlikEngineSettings


def _build_client() -> QlikEngineClient:
    return QlikEngineClient(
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


def test_extract_pivot_table_rows_preserves_headers_and_totals():
    client = _build_client()

    pivot_pages = [
        {
            "qLeft": [
                {"qText": "Totais", "qType": "T", "qSubNodes": []},
                {"qText": "[IN] - Acao de Contorno", "qType": "N", "qSubNodes": []},
            ],
            "qTop": [
                {"qText": "Totais", "qType": "T", "qSubNodes": []},
                {"qText": "Ana", "qType": "N", "qSubNodes": []},
                {"qText": "Bruno", "qType": "N", "qSubNodes": []},
            ],
            "qData": [
                [
                    {"qText": "228:15", "qNum": 228.25},
                    {"qText": "37:55", "qNum": 37.92},
                    {"qText": "04:20", "qNum": 4.33},
                ],
                [
                    {"qText": "02:30", "qNum": 2.5},
                    {"qText": "02:30", "qNum": 2.5},
                    {"qText": "-", "qNum": None},
                ],
            ],
        }
    ]

    extracted = client._extract_pivot_table_rows(pivot_pages, row_header_title="Projeto")

    assert extracted["column_headers"] == ["Totais", "Ana", "Bruno"]
    assert extracted["row_headers"] == ["Totais", "[IN] - Acao de Contorno"]
    assert len(extracted["rows"]) == 2
    assert extracted["rows"][0]["Projeto"]["text"] == "Totais"
    assert extracted["rows"][0]["Totais"]["text"] == "228:15"
    assert extracted["rows"][0]["Ana"]["text"] == "37:55"
    assert extracted["rows"][1]["Projeto"]["text"] == "[IN] - Acao de Contorno"
    assert extracted["rows"][1]["Totais"]["text"] == "02:30"
    assert extracted["rows"][1]["Bruno"]["text"] == "-"
    assert "column_4" not in extracted["rows"][0]


def test_extract_pivot_table_rows_flattens_hierarchical_top_headers():
    client = _build_client()

    pivot_pages = [
        {
            "qLeft": [
                {"qText": "Totais", "qType": "T", "qSubNodes": []},
                {"qText": "[IN] - Acao de Contorno", "qType": "N", "qSubNodes": []},
            ],
            "qTop": [
                {
                    "qText": "Horas Reportadas",
                    "qType": "N",
                    "qSubNodes": [
                        {"qText": "Totais", "qType": "T", "qSubNodes": []},
                        {"qText": "Ana", "qType": "N", "qSubNodes": []},
                    ],
                }
            ],
            "qData": [
                [
                    {"qText": "228:15", "qNum": 228.25},
                    {"qText": "37:55", "qNum": 37.92},
                ],
                [
                    {"qText": "02:30", "qNum": 2.5},
                    {"qText": "02:30", "qNum": 2.5},
                ],
            ],
        }
    ]

    extracted = client._extract_pivot_table_rows(pivot_pages, row_header_title="Projeto")

    assert extracted["column_headers"] == ["Totais", "Ana"]
    assert extracted["rows"][0]["Totais"]["text"] == "228:15"
    assert extracted["rows"][0]["Ana"]["text"] == "37:55"
    assert "Horas Reportadas / Ana" not in extracted["column_headers"]
