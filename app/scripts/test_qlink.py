"""
Uso:
    python -m app.scripts.test_qlik <APP_ID> <OBJECT_ID>
Mostra configuração e lê (mock ou real) o valor do KPI.
"""
import sys
from app.qlik_client import QlikClient
from app.settings import settings

def main():
    if len(sys.argv) != 3:
        print("Uso: python -m app.scripts.test_qlik <APP_ID> <OBJECT_ID>")
        sys.exit(1)

    app_id, object_id = sys.argv[1], sys.argv[2]
    print(f"Host: {settings.QLIK_HOST}  Proxy: {settings.QLIK_VIRTUAL_PROXY or '# deixe vazio se não usa'}")
    print(f"Certs: root={settings.QLIK_CERT_ROOT} client={settings.QLIK_CERT_CLIENT} key={settings.QLIK_CERT_KEY}")
    print(f"X-Qlik-User: {settings.QLIK_XQLIK_USER}")
    print(f"App={app_id}  Object={object_id}\n")

    client = QlikClient()
    try:
        value = client.get_kpi_value(app_id, object_id)
    except NotImplementedError as e:
        print("✖ Cliente real não implementado:", e)
        sys.exit(2)

    print(f"✔ Valor do KPI: {{'name': '{object_id}', 'value': {value}}}")

if __name__ == "__main__":
    main()
