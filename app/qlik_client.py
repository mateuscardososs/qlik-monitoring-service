import json, ssl, uuid
from websocket import create_connection
from .settings import settings

class QlikEngineClient:
    def __init__(self):
        vpx = (settings.QLIK_VIRTUAL_PROXY or "").strip("/")
        base = f"wss://{settings.QLIK_HOST}"
        path = f"/{vpx}/app/" if vpx else "/app/"
        # você pode incluir o appId na URL para melhor roteamento
        self.url = f"{base}{path}{settings.QLIK_APP_ID}"
        self.ws = None
        self._id = 0

    def _next_id(self): 
        self._id += 1; 
        return self._id

    def connect(self):
        sslopt = {
            "cert_reqs": ssl.CERT_REQUIRED,
            "ca_certs": settings.QLIK_CERT_ROOT,
            "certfile": settings.QLIK_CERT_CLIENT,
            "keyfile": settings.QLIK_CERT_KEY,
        }
        headers = [("X-Qlik-User", settings.QLIK_XQLIK_USER)]
        self.ws = create_connection(self.url, sslopt=sslopt, header=[f"{k}: {v}" for k,v in headers])
        # OnConnected deve chegar aqui
        return self.ws

    def send(self, method: str, handle: int, params: list | dict | None = None):
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "handle": handle,
            "method": method,
            "params": params or []
        }
        self.ws.send(json.dumps(payload))
        raw = self.ws.recv()
        return json.loads(raw)

    def open_doc(self):
        # se a URL já inclui o appId, ainda assim chame OpenDoc pra contexto de App
        res = self.send("OpenDoc", -1, [settings.QLIK_APP_ID])
        handle = res["result"]["qReturn"]["qHandle"]
        return handle

    def get_object_handle(self, app_handle: int, object_id: str):
        res = self.send("GetObject", app_handle, [object_id])
        return res["result"]["qReturn"]["qHandle"]

    def get_layout(self, obj_handle: int):
        res = self.send("GetLayout", obj_handle, [])
        return res["result"]["qLayout"]

    def read_kpi_value(self, object_id: str | None = None):
        if not self.ws:
            self.connect()
        app_h = self.open_doc()
        obj_h = self.get_object_handle(app_h, object_id or settings.QLIK_OBJECT_ID)
        layout = self.get_layout(obj_h)
        # KPI geralmente expõe em qHyperCube / qGrandTotalRow[0]
        cube = layout.get("qHyperCube") or {}
        gt = (cube.get("qGrandTotalRow") or [])
        if gt and "qNum" in gt[0]:
            val = gt[0]["qNum"]
        else:
            # fallback: primeiro datapage/cell
            pages = (cube.get("qDataPages") or [])
            val = None
            if pages:
                cells = pages[0]["qMatrix"][0][0]
                val = cells.get("qNum", cells.get("qText"))
        title = layout.get("qMeta", {}).get("title") or layout.get("title", "KPI")
        return title, val
