import logging
import sys
from pathlib import Path

# Logging basico para inspecionar o trafego JSON
logging.basicConfig(level=logging.DEBUG, format="%(asctime)s - %(levelname)s - %(name)s - %(message)s")

# Garante que o diretório raiz (onde ficam src e tests) está no PYTHONPATH
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.qlik.engine_client import QlikEngineClient
from src.configs.settings import get_settings


settings = get_settings()
client = None

try:
    print("Iniciando o cliente e validando certificados...")
    client = QlikEngineClient(settings, wire_logging=True)

    print("Conexao global estabelecida. Buscando lista de Apps...")
    app_list = client.get_app_list()

    print("\n✓ Sucesso: Lista de Apps Acessiveis:")
    print(f"Total de Apps: {len(app_list)}")
    print(app_list[["qDocId", "qTitle"]].head())

    if not app_list.empty:
        primeiro_app_id = app_list["qDocId"].iloc[0]
        print(f"\nAbrindo App para teste (ID: {primeiro_app_id})...")

        client.open_doc(primeiro_app_id)
        print(f"✓ Sucesso: App {primeiro_app_id} aberto. Handle do documento: {client._doc_handle}")

        print("\n--- TESTE DE EXTRACAO: AVALIANDO KPI ---")
        kpi_expression = "=Count(distinct $Table)"
        kpi_value = client.evaluate_ex(kpi_expression)
        print(f"Expressao Qlik: {kpi_expression}")
        print(f"Resultado do KPI: {kpi_value}")

        print("\n--- TESTE DE EXTRACAO: OBTENDO LAYOUT ---")
        layout = client.get_layout()
        print(
            f"Propriedades do Layout do App: qTitle='{layout.get('qTitle')}', qLastReloadTime='{layout.get('qLastReloadTime')}'"
        )
    else:
        print("\nNenhum aplicativo encontrado ou lista vazia.")

except Exception as e:
    print("\n⚠ ERRO CRITICO ENCONTRADO:")
    print(e)

finally:
    if client:
        client.close()
        print("\nConexao WebSocket fechada.")
