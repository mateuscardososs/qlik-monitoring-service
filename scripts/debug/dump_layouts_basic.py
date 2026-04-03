import websocket
import ssl
import json
from pathlib import Path

# ----------------------------
# CONFIG QLIK
# ----------------------------
HOST = "qlik.example.local"
PORT = 4747
XRFKEY = "ABCDEFG123456789"
APP_ID = "REMOVIDO_QLIK_APP_ID"

OBJECT_IDS = [
    "rEcdyDr",
    "3553ba43-2691-4f8c-8190-a34596debc38",
    "a43ff647-3747-4d80-b01b-0c5fbc4aa685",
]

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
        "params": params if params is not None else {},
    }
    ws.send(json.dumps(req))
    return request_id


def receive(ws):
    return json.loads(ws.recv())


def main():
    print(f"Tentando conectar a: {WSS_URL}")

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

    print("\n📂 Enviando OpenDoc...")
    send_request(ws, "OpenDoc", -1, {"qDocName": APP_ID})
    open_doc_res = receive(ws)
    print("Resposta OpenDoc:", open_doc_res)

    if "result" not in open_doc_res:
        print("❌ Falha ao abrir documento.")
        return

    doc_handle = open_doc_res["result"]["qReturn"]["qHandle"]
    print(f"🎯 Documento aberto! Handle: {doc_handle}")

    out_dir = Path("layouts_dump")
    out_dir.mkdir(exist_ok=True)

    for obj_id in OBJECT_IDS:
        print(f"\n🔎 Buscando objeto: {obj_id}")

        send_request(ws, "GetObject", doc_handle, {"qId": obj_id})
        obj_res = receive(ws)

        if "result" not in obj_res or "qReturn" not in obj_res["result"]:
            print(f"❌ Falha ao pegar handle do objeto {obj_id}")
            continue

        obj_handle = obj_res["result"]["qReturn"]["qHandle"]
        print(f"📌 Handle: {obj_handle}")

        send_request(ws, "GetLayout", obj_handle)
        layout_res = receive(ws)

        if "result" not in layout_res:
            print(f"❌ Falha ao pegar layout de {obj_id}")
            continue

        layout = layout_res["result"]["qLayout"]

        out_file = out_dir / f"layout_{obj_id}.json"
        data = json.dumps(layout, indent=2, ensure_ascii=False)

# força UTF-8 na escrita
        out_file.write_text(data, encoding="utf-8")
        print(f"💾 Layout de {obj_id} salvo em: {out_file.resolve()}")


    ws.close()
    print("\n🔌 Conexão fechada.")


if __name__ == "__main__":
    main()
