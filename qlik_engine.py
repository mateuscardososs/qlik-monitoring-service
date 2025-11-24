import websocket
import ssl
import json
import pandas as pd

HOST = "qlik.example.local"
PORT = 4747
XRFKEY = "ABCDEFG123456789"

CERTS_PATH = "certificados/"
CLIENT_CERT = CERTS_PATH + "client.pem"
CLIENT_KEY = CERTS_PATH + "client_key.pem"

HEADERS = {
    "X-Qlik-User": "UserDirectory=TRF5;UserId=REMOVIDO_QLIK_USER_ID",
    "X-Qlik-Xrfkey": XRFKEY,
}

def extract_hypercube(app_id, object_id):
    wss = f"wss://{HOST}:{PORT}/app/{app_id}?reloadUri=true&xrfkey={XRFKEY}"

    ssl_context = ssl._create_unverified_context()
    ssl_context.load_cert_chain(certfile=CLIENT_CERT, keyfile=CLIENT_KEY)

    ws = websocket.create_connection(wss, header=HEADERS, sslopt={"context": ssl_context})
    ws.recv()  # OnConnected

    # OpenDoc
    send = lambda m,h,p: ws.send(json.dumps({"jsonrpc":"2.0","id":99,"method":m,"handle":h,"params":p}))
    recv = lambda: json.loads(ws.recv())

    send("OpenDoc", -1, {"qDocName": app_id})
    recv()

    # GetObject
    send("GetObject", 1, {"qId": object_id})
    obj = recv()
    obj_handle = obj["result"]["qReturn"]["qHandle"]

    # GetLayout
    send("GetLayout", obj_handle, {})
    layout = recv()["result"]["qLayout"]

    cube = layout["qHyperCube"]
    dims = [d["qFallbackTitle"] for d in cube["qDimensionInfo"]]
    meas = [m["qFallbackTitle"] for m in cube["qMeasureInfo"]]
    cols = dims + meas

    rows = []
    for page in cube["qDataPages"]:
        for row in page["qMatrix"]:
            parsed = []
            for cell in row:
                parsed.append(cell["qNum"] if isinstance(cell.get("qNum"), (int,float)) else cell["qText"])
            rows.append(parsed)

    ws.close()
    return pd.DataFrame(rows, columns=cols)
