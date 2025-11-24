import websocket
import json
import ssl
import sys
import pandas as pd
from pathlib import Path

# ----------------------------------------------------
# CONFIGURAÇÕES DE CONEXÃO
# ----------------------------------------------------
HOST = "qlik.example.local"
PORT = 4747
XRFKEY = "ABCDEFG123456789"
APP_ID = "REMOVIDO_QLIK_APP_ID"

# ID do objeto (barchart "Quantidade")
OBJECT_ID = "a43ff647-3747-4d80-b01b-0c5fbc4aa685"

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
    # SSL sem verificação de CA (para teste interno)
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

    # 1) Abrir o documento
    print("\n📂 Enviando OpenDoc...")
    send_request(ws, "OpenDoc", -1, {"qDocName": APP_ID})
    open_doc_res = receive(ws)
    print("Resposta OpenDoc:", open_doc_res)

    if "result" not in open_doc_res or "qReturn" not in open_doc_res["result"]:
        print("❌ Falha ao abrir documento.")
        sys.exit(1)

    doc_handle = open_doc_res["result"]["qReturn"]["qHandle"]
    print(f"🎯 Documento aberto! Handle: {doc_handle}")

    # 2) Buscar o objeto
    print(f"\n🔎 Buscando objeto: {OBJECT_ID}")
    send_request(ws, "GetObject", doc_handle, {"qId": OBJECT_ID})
    obj_res = receive(ws)
    print("Resposta GetObject (resumida):",
          {k: obj_res.get(k) for k in ("jsonrpc", "id", "result")})

    if "result" not in obj_res or "qReturn" not in obj_res["result"]:
        print("❌ Não foi possível obter handle do objeto.")
        sys.exit(1)

    obj_handle = obj_res["result"]["qReturn"]["qHandle"]
    print(f"📌 Handle do objeto '{OBJECT_ID}': {obj_handle}")

    # 3) GetLayout do objeto
    print("\n📐 Chamando GetLayout...")
    send_request(ws, "GetLayout", obj_handle)
    layout_res = receive(ws)

    if "result" not in layout_res or "qLayout" not in layout_res["result"]:
        print("❌ GetLayout não retornou qLayout.")
        print(layout_res)
        sys.exit(1)

    layout = layout_res["result"]["qLayout"]

    cube = layout.get("qHyperCube")
    if not cube:
        print("❌ Objeto não possui qHyperCube no layout.")
        sys.exit(1)

    dim_infos = cube.get("qDimensionInfo", [])
    meas_infos = cube.get("qMeasureInfo", [])
    dim_names = [d.get("qFallbackTitle", f"Dim_{i}")
                 for i, d in enumerate(dim_infos)]
    meas_names = [m.get("qFallbackTitle", f"Measure_{i}")
                  for i, m in enumerate(meas_infos)]
    col_names = dim_names + meas_names

    print("\n📑 Colunas identificadas no HyperCube:")
    for name in col_names:
        print(" -", name)

    # 4) Ler dados de qDataPages
    data_pages = cube.get("qDataPages", [])
    if not data_pages:
        print("⚠️ qDataPages vazio. Em alguns casos é preciso chamar GetHyperCubeData.")
        sys.exit(1)

    rows = []
    for page in data_pages:
        for row in page.get("qMatrix", []):
            parsed_row = []
            for cell in row:
                if isinstance(cell.get("qNum"), (int, float)) and not str(cell.get("qNum")).lower() == "nan":
                    parsed_row.append(cell.get("qNum"))
                else:
                    parsed_row.append(cell.get("qText"))
            rows.append(parsed_row)

    df = pd.DataFrame(rows, columns=col_names)

    print("\n✅ DataFrame criado!")
    print(df.head())

    # 5) Total geral
    grand_total_row = cube.get("qGrandTotalRow") or []
    if grand_total_row:
        total_qtd = grand_total_row[0].get("qNum")
        print(f"\nΣ Total de '{meas_names[0]}': {total_qtd}")

    # 6) Salvar em CSV
    out_csv = Path(f"dados_{OBJECT_ID}.csv")
    df.to_csv(out_csv, index=False, encoding="utf-8-sig")
    print(f"\n💾 Dados salvos em: {out_csv.resolve()}")

except Exception as e:
    print("\n❌ ERRO:", e)

finally:
    if ws:
        ws.close()
        print("\n🔌 Conexão fechada.")
