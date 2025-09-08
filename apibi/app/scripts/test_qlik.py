# app/scripts/test_qlik.py
import sys
import asyncio
import inspect
import traceback

from app.settings import settings
from app.qlik_client import QlikClient


def usage_and_exit():
    print("Uso:")
    print("  python -m app.scripts.test_qlik <APP_ID> <OBJECT_ID> [SHEET_ID]")
    print("")
    print("Exemplo:")
    print("  python -m app.scripts.test_qlik REMOVIDO_QLIK_APP_ID REMOVIDO_QLIK_OBJECT_ID")
    sys.exit(2)


def main():
    if len(sys.argv) < 3:
        usage_and_exit()

    app_id = sys.argv[1]
    object_id = sys.argv[2]
    sheet_id = sys.argv[3] if len(sys.argv) > 3 else None

    print(f"Host: {settings.QLIK_HOST}  Proxy: {settings.QLIK_VIRTUAL_PROXY or '(sem proxy)'}")
    print(f"Certs: root={settings.QLIK_CERT_ROOT} client={settings.QLIK_CERT_CLIENT} key={settings.QLIK_CERT_KEY}")
    print(f"X-Qlik-User: {settings.QLIK_XQLIK_USER}")
    print(f"App={app_id}  Object={object_id}" + (f"  Sheet={sheet_id}" if sheet_id else ""))

    client = QlikClient(
        host=settings.QLIK_HOST,
        virtual_proxy=settings.QLIK_VIRTUAL_PROXY or "",
        cert_root=settings.QLIK_CERT_ROOT,
        cert_client=settings.QLIK_CERT_CLIENT,
        cert_key=settings.QLIK_CERT_KEY,
        xqlik_user=settings.QLIK_XQLIK_USER,
    )

    try:
        fn = getattr(client, "get_kpi_value")
        if inspect.iscoroutinefunction(fn):
            value = asyncio.run(fn(app_id=app_id, object_id=object_id, sheet_id=sheet_id))
        else:
            value = fn(app_id=app_id, object_id=object_id, sheet_id=sheet_id)
        print("\n✔ Valor do KPI:", value)
    except Exception:
        print("\n✖ ERRO ao buscar KPI:")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
