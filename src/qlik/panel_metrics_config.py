PANEL_METRICS = {
    # ... (outros painéis, se já tiver)

    "dashboard_comite_e_comissoes": {
        "app_id": "REMOVIDO_QLIK_APP_ID",
        "label": "Dashboard Comitê e Comissões",
        "objects": [
            {
                "id": "rEcdyDr",
                "type": "kpi",  # advanced KPI
                "name": "KPI principal – total de membros em comitês",
                # se o seu semantic_snapshot usar algum campo extra pra KPIs,
                # tipo "role" ou "category", você pode colocar aqui:
                # "role": "kpi_total_membros",
            },
            {
                "id": "3553ba43-2691-4f8c-8190-a34596debc38",
                "type": "hypercube",  # gráfico de pizza
                "name": "Distribuição de membros por comitê (pizza)",
                "dimension_label": "Comitê",
                "measure_label": "Quantidade",
                # se o semantic_snapshot aceitar:
                # "mode": "distribution",
            },
            {
                "id": "a43ff647-3747-4d80-b01b-0c5fbc4aa685",
                "type": "hypercube",  # gráfico de barras/linha
                "name": "Quantidade de membros por comitê (barras)",
                "dimension_label": "Comitê",
                "measure_label": "Quantidade",
                # "mode": "ranking",
            },
        ],
    },
}
