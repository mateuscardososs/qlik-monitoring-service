from src.configs.settings import Settings
from src.qlik.engine_client import QlikEngineClient

# Painel: link /sense/app/7a96ca30-4348-4a79-8ec3-1aef1a5881f8
APP_ID = "7a96ca30-4348-4a79-8ec3-1aef1a5881f8"

# KPIs da foto + o objeto childObject informado
OBJECT_IDS = [
    # KPIs da foto
    "adJGEL",
    "CRHRpf",
    "eVeUJ",
    "hxERQJ",
    "JemSah",
]


def main():
    settings = Settings()
    engine = QlikEngineClient(settings, wire_logging=False)

    try:
        print(">> Abrindo app...", APP_ID)
        engine.open_doc(APP_ID)

        print(">> Objetos a testar:")
        for oid in OBJECT_IDS:
            print("   -", oid)

        for obj_id in OBJECT_IDS:
            print("\n-------------------------")
            print(f"Objeto: {obj_id}")
            print("-------------------------")

            try:
                info = engine.get_kpi_info(obj_id)

                print(f"Título   : {info['title']}")
                print(f"Expressão: {info['expression']}")
                print(f"Valor    : {info['value']}")
            except Exception as e:
                # se não der para extrair (ex: childObject sem HyperCube), não quebra o script
                print(f"❌ Não foi possível extrair KPI: {e}")

    finally:
        engine.close()
        print("\n✔ TESTE FINALIZADO.")


if __name__ == "__main__":
    main()
