import websocket
import json
import ssl
import sys

HOST = "qlik.example.local"
PORT = 4747
XRFKEY = "ABCDEFG123456789"
APP_ID = "REMOVIDO_QLIK_APP_ID"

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
        "params": params if params else {}
    }
    ws.send(json.dumps(req))
    return request_id

def receive(ws):
    resp = ws.recv()
    return json.loads(resp)

print(f"Tentando conectar a: {WSS_URL}")
ws = None

try:
    ssl_context = ssl._create_unverified_context()
    ssl_context.load_cert_chain(certfile=CLIENT_CERT, keyfile=CLIENT_KEY)

    ws = websocket.create_connection(WSS_URL, header=HEADERS, sslopt={"context": ssl_context})
    print("✅ Conexão estabelecida.")

    hello = receive(ws)
    print("Mensagem inicial:", hello)

    # ------------------------------------------------
    # 1) ABRIR O DOCUMENTO MANUALMENTE
    # ------------------------------------------------
    print("\n📂 Enviando OpenDoc...")
    send_request(ws, "OpenDoc", -1, {"qDocName": APP_ID})

    open_doc_res = receive(ws)
    print("Resposta OpenDoc:", open_doc_res)

    if "result" not in open_doc_res or "qReturn" not in open_doc_res["result"]:
        print("❌ Falha ao abrir documento. Resposta:")
        print(open_doc_res)
        sys.exit()

    doc_handle = open_doc_res["result"]["qReturn"]["qHandle"]
    print(f"🎯 Documento aberto! Handle real: {doc_handle}")

    # ------------------------------------------------
    # 2) AGORA SIM: TESTE EvaluateEx
    # ------------------------------------------------
    print("\n📊 Testando EvaluateEx (Sum(1))...")
    send_request(ws, "EvaluateEx", doc_handle, {"qExpression": "Sum(1)"})
    eval_res = receive(ws)

    print("\n🔎 Resposta EvaluateEx:", eval_res)

    if "result" in eval_res:
        qv = eval_res["result"]["qValue"]
        print("\nResultado:")
        print("qText =", qv.get("qText"))
        print("qIsNumeric =", qv.get("qIsNumeric"))
        print("qNumber =", qv.get("qNumber"))
    else:
        print("❌ EvaluateEx não retornou result.")

except Exception as e:
    print("ERRO:", e)

finally:
    if ws:
        ws.close()
        print("\n🔌 Conexão fechada.")
