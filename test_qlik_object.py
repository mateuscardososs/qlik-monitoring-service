import websocket
import json
import ssl
import sys
from pathlib import Path

# ----------------------------------------------------
# CONFIGURAÇÕES DE CONEXÃO
# ----------------------------------------------------
HOST = "qlik.example.local"
PORT = 4747
XRFKEY = "ABCDEFG123456789"
APP_ID = "REMOVIDO_QLIK_APP_ID"

# ID do objeto que você já tinha
OBJECT_ID = "a43ff647-3747-4d80-b01b-0c5fbc4aa685"

# Caminho dos Certificados
CERTS_PATH = "certificados/"
CLIENT_CERT = CERTS_PATH + "client.pem"
CLIENT_KEY = CERTS_PATH + "client_key.pem"

HEADERS = {
    "X-Qlik-User": "UserDirectory=TRF5;UserId=REMOVIDO_QLIK_USER_ID",
    "X-Qlik-Xrfkey": XRFKEY,
}

WSS_URL = f"wss://{HOST}:{PORT}/app/{APP_ID}?reloadUri=true&xrfkey={XRFKEY}"

request_id = 0


def send_request(ws, method, handle, params=None):
    global request_id
    request_id += 1
    req = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
        "handle": handle,
        "params": params if params else {},
    }
    ws.send(json.dumps(req))
    return request_id


def receive(ws):
    resp = ws.recv()
    return json.loads(resp)


print(f"Tentando conectar a: {WSS_URL}")
ws = None

try:
    # SSL sem verificação de CA (apenas para teste)
    ssl_context = ssl._create_unverified_context()
    ssl_context.load_cert_chain(certfile=CLIENT_CERT, keyfile=CLIENT_KEY)

    ws = websocket.create_connection(
        WSS_URL,
        header=HEADERS,
        sslopt={"context": ssl_context},
    )
    print("✅ Conexão estabelecida.")

    hello = receive(ws)
    print("Mensagem inicial:", hello)

    # ------------------------------------------------
    # 1) ABRIR O DOCUMENTO
    # ------------------------------------------------
    print("\n📂 Enviando OpenDoc...")
    send_request(ws, "OpenDoc", -1, {"qDocName": APP_ID})
    open_doc_res = receive(ws)
    print("Resposta OpenDoc:", open_doc_res)

    if "result" not in open_doc_res or "qReturn" not in open_doc_res["result"]:
        print("❌ Falha ao abrir documento.")
        sys.exit(1)

    doc_handle = open_doc_res["result"]["qReturn"]["qHandle"]
    print(f"🎯 Documento aberto! Handle: {doc_handle}")

    # ------------------------------------------------
    # 2) PEGAR HANDLE DO OBJETO (GetObject)
    # ------------------------------------------------
    print(f"\n🔎 Buscando objeto: {OBJECT_ID}")
    send_request(ws, "GetObject", doc_handle, {"qId": OBJECT_ID})
    obj_res = receive(ws)
    print("Resposta GetObject (resumida):", {k: obj_res.get(k) for k in ("jsonrpc", "id", "result")})

    if "result" not in obj_res or "qReturn" not in obj_res["result"]:
        print("❌ Não foi possível obter handle do objeto.")
        sys.exit(1)

    obj_handle = obj_res["result"]["qReturn"]["qHandle"]
    print(f"📌 Handle do objeto '{OBJECT_ID}': {obj_handle}")

    # ------------------------------------------------
    # 3) PEGAR LAYOUT DO OBJETO (GetLayout)
    # ------------------------------------------------
    print("\n📐 Chamando GetLayout...")
    send_request(ws, "GetLayout", obj_handle)
    layout_res = receive(ws)

    if "result" not in layout_res or "qLayout" not in layout_res["result"]:
        print("❌ GetLayout não retornou qLayout.")
        print(layout_res)
        sys.exit(1)

    layout = layout_res["result"]["qLayout"]

    # ------------------------------------------------
    # 4) SALVAR LAYOUT EM JSON PARA ANÁLISE
    # ------------------------------------------------
    out_path = Path(f"layout_{OBJECT_ID}.json")
    out_path.write_text(json.dumps(layout, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\n💾 Layout salvo em: {out_path.resolve()}")

    # ------------------------------------------------
    # 5) TENTAR ACHAR EXPRESSÕES DAS MEDIDAS (SE HOUVER HYPERCUBE)
    # ------------------------------------------------
    # Dependendo do tipo (KPI simples, advanced-kpi, etc.) a estrutura muda.
    # Vamos tentar pegar info padrão de HyperCube, se existir.

    if "qHyperCube" in layout:
        cube = layout["qHyperCube"]
        measures = cube.get("qMeasureInfo", [])

        print("\n📊 Medidas encontradas no HyperCube:")
        for i, m in enumerate(measures):
            print(f"  Medida #{i+1}:")
            print("    Título :", m.get("qFallbackTitle"))
            qdef = m.get("qDef") or {}
            print("    Expr   :", qdef.get("qDef"))
    else:
        print("\nℹ️ Layout não tem qHyperCube na raiz. Verifique o JSON salvo para entender a estrutura do objeto.")

except Exception as e:
    print("\n❌ ERRO:", e)

finally:
    if ws:
        ws.close()
        print("\n🔌 Conexão fechada.")
