from __future__ import annotations

import logging

from qlik.engine_client import QlikEngineClient, QlikEngineSettings


def test_log_field_name_diagnostics_reports_exact_and_likely_matches(caplog):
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

    client.get_available_field_names = lambda include_sys_vars=False: [  # type: ignore[method-assign]
        "Projeto",
        "Projeto Nome",
        "Ano_Reportado",
        "Ano Reportado",
        "Mes Reportado",
        "Mês Reportado",
        "Outra Coluna",
    ]

    with caplog.at_level(logging.INFO, logger="qlik.engine_client"):
        client.log_field_name_diagnostics(["Projeto", "Ano Reportado", "Mês Reportado"])

    text = caplog.text
    assert "Campos Qlik disponiveis encontrados total=7" in text
    assert "termo=Projeto" in text
    assert "exact_matches=['Projeto']" in text
    assert "Projeto Nome" in text
    assert "termo=Ano Reportado" in text
    assert "exact_matches=['Ano Reportado']" in text
    assert "Ano_Reportado" in text
    assert "termo=Mês Reportado" in text
    assert "exact_matches=['Mês Reportado']" in text
    assert "Mes Reportado" in text


def test_available_fields_exposes_visual_and_technical_names(monkeypatch):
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
    monkeypatch.setattr(client, "_require_doc_handle", lambda: 1)
    monkeypatch.setattr(
        client,
        "_send_request",
        lambda *_args, **_kwargs: {
            "qtr": [
                {
                    "qName": "WorklogFact",
                    "qFields": [
                        {"qName": "Worklog anoReportado", "qTags": ["$numeric"], "qCardinal": 5},
                        {"qName": "Projeto", "qTags": ["$text"], "qCardinal": 20},
                    ],
                }
            ]
        },
    )

    fields = client.get_available_fields()

    assert fields[0]["technical_name"] == "Projeto"
    assert fields[0]["display_name"] == "Projeto"
    assert fields[1]["technical_name"] == "Worklog anoReportado"
    assert fields[1]["display_name"] == "Ano Reportado"
    assert fields[1]["distinct_count"] == 5
