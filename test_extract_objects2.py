from src.configs.settings import Settings
from src.qlik.engine_client import QlikEngineClient

# Painel: aquele do link /sense/app/4fc6794f-7af4-4fd7-9c48-c8730be3614f
APP_ID = "4fc6794f-7af4-4fd7-9c48-c8730be3614f"

# Todos os KPIs + 2 linecharts para teste
OBJECT_IDS = [
    # KPIs
    
    "adJGEL",
    "eVeUJ",
    "a56beb3e-397b-4331-a26c-11342dcd1c3d",
]


def main():
    settings = Settings()
    # se quiser ver o wire do websocket, troca para True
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
                # mensagem amigável se o objeto não tiver HyperCube/medidas
                print(f"❌ Não foi possível extrair KPI: {e}")

    finally:
        engine.close()
        print("\n✔ TESTE FINALIZADO.")


if __name__ == "__main__":
    main()
