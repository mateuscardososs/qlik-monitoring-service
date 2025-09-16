from __future__ import annotations

import json
import os
import ssl
import uuid
from typing import Optional, Tuple, Any, Dict

import websocket  # websocket-client
from .settings import settings

class QlikClient:
    """
    Cliente Qlik. Por padrão lê configs de app.settings.
    Se QLIK_MOCK=True, devolve valor fake.
    """

    def __init__(
        self,
        host: Optional[str] = None,
        virtual_proxy: Optional[str] = None,
        cert_root: Optional[str] = None,
        cert_client: Optional[str] = None,
        cert_key: Optional[str] = None,
        xqlik_user: Optional[str] = None,
        force_mock: Optional[bool] = None,
    ):
        self.host = (host or settings.QLIK_HOST).strip()
        self.virtual_proxy = (virtual_proxy if virtual_proxy is not None else settings.QLIK_VPROXY).strip("/")

        # caminhos dos certs
        self.cert_root = cert_root or settings.ROOT_CERT_PATH
        self.cert_client = cert_client or settings.CLIENT_CERT_PATH
        self.cert_key = cert_key or settings.CLIENT_KEY_PATH

        # ex.: "UserDirectory=INTERNAL; UserId=sa_engine"
        self.xqlik_user = xqlik_user if xqlik_user is not None else settings.XQLIK_USER

        # modo mock
        if force_mock is None:
            self.mock = settings.QLIK_MOCK
        else:
            self.mock = bool(force_mock)

        if not self.mock and not self.host:
            raise ValueError("QLIK_HOST não configurado (ver .env).")

    # ----------------------------- Público -----------------------------
    def get_kpi_value(self, app_id: str, object_id: str, sheet_id: Optional[str] = None) -> Dict[str, Any]:
        if self.mock:
            return {"name": object_id, "value": 123.45}

        layout = self._fetch_object_layout(app_id=app_id, object_id=object_id)
        value, text = self._extract_value_from_layout(layout)
        out: Dict[str, Any] = {"name": object_id, "value": value}
        if text is not None:
            out["text"] = text
        return out

    # ----------------------------- Interno -----------------------------
    def _engine_ws_url(self) -> Tuple[str, Dict[str, str]]:
        xrfkey = uuid.uuid4().hex[:16]
        origin = f"https://{self.host}"
        if self.virtual_proxy:
            url = f"wss://{self.host}/{self.virtual_proxy}/app/engineData?Xrfkey={xrfkey}"
        else:
            url = f"wss://{self.host}:4747/app/engineData?Xrfkey={xrfkey}"

        headers = {
            "X-Qlik-Xrfkey": xrfkey,
            "Origin": origin,
        }
        if self.xqlik_user:
            headers["X-Qlik-User"] = self.xqlik_user

        return url, headers

    def _ssl_opts(self) -> Dict[str, Any]:
        # validação básica de caminhos
        for p in (self.cert_root, self.cert_client, self.cert_key):
            if p and not os.path.exists(p):
                raise FileNotFoundError(f"Certificado/Chave não encontrado: {p}")

        ssl_context = ssl.create_default_context(
            purpose=ssl.Purpose.SERVER_AUTH,
            cafile=self.cert_root or None
        )
        if self.cert_client and self.cert_key:
            ssl_context.load_cert_chain(certfile=self.cert_client, keyfile=self.cert_key)

        ssl_context.minimum_version = ssl.TLSVersion.TLSv1_2
        return {"sslopt": {"context": ssl_context}}

    def _ws_connect(self) -> websocket.WebSocket:
        url, headers = self._engine_ws_url()
        opts = self._ssl_opts()
        header_list = [f"{k}: {v}" for k, v in headers.items()]
        ws = websocket.create_connection(url, header=header_list, **opts)
        return ws

    def _rpc(self, ws: websocket.WebSocket, method: str, handle: int, params: Any, _id: int) -> Dict[str, Any]:
        payload = {"method": method, "handle": handle, "params": params, "id": _id, "jsonrpc": "2.0"}
        ws.send(json.dumps(payload))
        raw = ws.recv()
        resp = json.loads(raw)

        if "error" in resp:
            raise RuntimeError(f"Engine error [{method}]: {resp['error']}")
        return resp.get("result") or {}

    def _fetch_object_layout(self, app_id: str, object_id: str) -> Dict[str, Any]:
        ws = self._ws_connect()
        try:
            r1 = self._rpc(ws, "OpenDoc", -1, [app_id], 1)
            doc_handle = r1.get("qReturn", {}).get("qHandle", 1)

            r2 = self._rpc(ws, "GetObject", doc_handle, [object_id], 2)
            obj_handle = r2.get("qReturn", {}).get("qHandle")
            if obj_handle is None:
                raise RuntimeError("GetObject não retornou handle do objeto.")

            r3 = self._rpc(ws, "GetLayout", obj_handle, [], 3)
            layout = r3.get("qLayout", {})
            return layout
        finally:
            try:
                ws.close()
            except Exception:
                pass

    def _extract_value_from_layout(self, layout: Dict[str, Any]) -> Tuple[Optional[float], Optional[str]]:
        if isinstance(layout, dict) and ("qNum" in layout or "qText" in layout):
            return layout.get("qNum"), layout.get("qText")

        qhc = layout.get("qHyperCube") or layout.get("qHyperCubeDef") or {}
        gtot = qhc.get("qGrandTotalRow")
        if gtot and isinstance(gtot, list) and gtot and isinstance(gtot[0], dict):
            num = gtot[0].get("qNum")
            txt = gtot[0].get("qText")
            return num, txt

        pages = qhc.get("qDataPages")
        if pages and isinstance(pages, list) and pages:
            try:
                cell = pages[0]["qMatrix"][0][0]
                return cell.get("qNum"), cell.get("qText")
            except Exception:
                pass

        return None, None


# ------------- WhatsApp helper (igual ao seu) -------------
import httpx
BASE = "https://graph.facebook.com/v21.0"

async def send_text(to_e164: str, body: str):
    url = f"{BASE}/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
    payload = {
        "messaging_product": "whatsapp",
        "to": to_e164,
        "type": "text",
        "text": {"body": body}
    }
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(url, headers={
            "Authorization": f"Bearer {settings.WHATSAPP_TOKEN}",
            "Content-Type": "application/json"
        }, json=payload)
        r.raise_for_status()
        return r.json()
