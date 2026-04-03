from src.qlik.engine_client import QlikEngineClient
from src.configs.settings import Settings

# Ajuste aqui o APP_ID e o OBJETO que quer testar
APP_ID = "REMOVIDO_QLIK_APP_ID"
OBJECT_ID = "rEcdyDr"  # ou 3553ba43-..., 2b4c15b8-..., etc.

settings = Settings()
engine = QlikEngineClient(settings, wire_logging=False)

engine.open_doc(APP_ID)

print(f"\n>> Testando objeto {OBJECT_ID}\n")

try:
    info = engine.get_kpi_info(OBJECT_ID)

    print("===== KPI INFO =====")
    print("ID       :", info["id"])
    print("Título   :", info["title"])
    print("Expressão:", info["expression"])
    print("Valor    :", info["value"])
    print("====================\n")

except Exception as e:
    print("❌ Erro ao extrair KPI:", e)

engine.close()
