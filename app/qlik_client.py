# app/qlik_client.py

from __future__ import annotations
import json
import os
import re
import ssl
import uuid
from typing import Optional, Tuple, Any, Dict

import websocket  # pip install websocket-client
from .settings import settings


def _normalize_host(raw: str) -> str:
    """
    Garante que o host esteja no formato FQDN/hostname SEM esquema e SEM barra/porta.
    Ex.: 'https://qlik.acme.com:443/' -> 'qlik.acme.com'
    """
    h = raw.strip()
    h = re.sub(r'^\s*https?://', '', h, flags=re.I)      # remove esquema
    h = h.split('/')[0]                                   # remove path
    h = h.split(':')[0]                                   # remove porta
    return h

class QlikClient:
    def __init__(
        self,
        host: Optional[str] = None,
        virtual_proxy: Optional[str] = None,
        cert_root: Optional[str] = None,
        cert_client: Optional[str] = None,
        cert_key: Optional[str] = None,
        xqlik_user: Optional[str] = None,
    ):
        raw_host = (host or settings.QLIK_HOST)
        if not raw_host:
            raise ValueError("QLIK_HOST não configurado (ver .env).")
        self.host = _normalize_host(raw_host)

        self.virtual_proxy = (
            virtual_proxy if virtual_proxy is not None else settings.QLIK_VPROXY
        ).strip("/")

        # caminhos (absolutos ou relativos a QLIK_CERTS_DIR)
        self.cert_root = cert_root or settings.ROOT_CERT_PATH
        self.cert_client = cert_client or settings.CLIENT_CERT_PATH
        self.cert_key = cert_key or settings.CLIENT_KEY_PATH

        # ex.: "UserDirectory=INTERNAL;UserId=sa_engine"
        self.xqlik_user = xqlik_user if xqlik_user is not None else settings.XQLIK_USER

    # ----------------------------- Públicos -----------------------------
    def get_kpi_value(self, app_id: str, object_id: str) -> Dict[str, Any]:
        layout = self._fetch_object_layout(app_id=app_id, object_id=object_id)
        value, text = self._extract_value_from_layout(layout)
        out: Dict[str, Any] = {"name": object_id, "value": value}
        if text is not None:
            out["text"] = text
        return out

    def create_sheet_in_app(self, app_id: str, sheet_title: str) -> Dict[str, Any]:
        sheet_props = {"qInfo": {"qType": "sheet"}, "qMetaDef": {"title": sheet_title}}
        return self._create_object_in_doc(app_id, sheet_props)

    def create_generic_object(self, app_id: str, object_properties: Dict[str, Any]) -> Dict[str, Any]:
        return self._create_object_in_doc(app_id, object_properties)

    # ----------------------------- Internos -----------------------------
    def _create_object_in_doc(self, app_id: str, properties: dict) -> dict:
        ws = self._ws_connect()
        try:
            r1 = self._rpc(ws, "OpenDoc", -1, [app_id], 1)
            doc_handle = r1.get("qReturn", {}).get("qHandle")
            if doc_handle is None:
                raise RuntimeError("OpenDoc não retornou handle de documento.")

            r2 = self._rpc(ws, "CreateObject", doc_handle, [properties], 2)
            obj_handle = r2.get("qReturn", {}).get("qHandle")
            if obj_handle is None:
                raise RuntimeError("CreateObject não retornou handle de objeto.")

            r3 = self._rpc(ws, "GetLayout", obj_handle, [], 3)
            return r3.get("qLayout", {})
        finally:
            self._safe_close_ws(ws)

    def _engine_ws_url(self) -> Tuple[str, Dict[str, str]]:
        """
        Monta URL e headers para o Engine WS.
        """
        xrfkey = uuid.uuid4().hex[:16]
        origin = f"https://{self.host}"
        if self.virtual_proxy:
            url = f"wss://{self.host}/{self.virtual_proxy}/app/engineData?xrfkey={xrfkey}"
        else:
            url = f"wss://{self.host}:4747/app/engineData?xrfkey={xrfkey}"

        headers = {"X-Qlik-Xrfkey": xrfkey, "Origin": origin}
        if self.xqlik_user:
            headers["X-Qlik-User"] = self.xqlik_user
        return url, headers

    def _ssl_opts(self) -> Dict[str, Any]:
        # validação básica dos caminhos
        for p in (self.cert_root, self.cert_client, self.cert_key):
            if p and not os.path.exists(p):
                raise FileNotFoundError(f"Certificado/Chave não encontrado: {p}")

        # Permite usar um bundle (root + intermediário) se existir
        ca_file = os.getenv("QLIK_CA_BUNDLE", "").strip() or self.cert_root

        ssl_context = ssl.create_default_context(
            purpose=ssl.Purpose.SERVER_AUTH,
            cafile=ca_file or None,
        )
        # exige verificação do servidor (padrão do create_default_context)
        ssl_context.check_hostname = True
        ssl_context.minimum_version = ssl.TLSVersion.TLSv1_2

        # certificado do cliente (mTLS)
        if self.cert_client and self.cert_key:
            # se a chave for protegida por senha, use password=os.getenv("QLIK_KEY_PASSWORD")
            ssl_context.load_cert_chain(certfile=self.cert_client, keyfile=self.cert_key)

        return {"sslopt": {"context": ssl_context, "server_hostname": self.host}}

    def _ws_connect(self) -> websocket.WebSocket:
        url, headers = self._engine_ws_url()

        # Permitir desabilitar X-Qlik-User via .env
        if os.getenv("QLIK_DISABLE_XQLIK_USER") in ("1", "true", "True", "yes"):
            headers.pop("X-Qlik-User", None)

        opts = self._ssl_opts()
        header_list = [f"{k}: {v}" for k, v in headers.items()]
        subprotocols = ["qlik-json", "json"]

        ws = websocket.create_connection(
            url,
            header=header_list,
            subprotocols=subprotocols,
            timeout=60,
            **opts,
        )
        return ws

    def _rpc(self, ws: websocket.WebSocket, method: str, handle: int, params: Any, _id: int) -> Dict[str, Any]:
        payload = {"method": method, "handle": handle, "params": params, "id": _id, "jsonrpc": "2.0"}
        ws.send(json.dumps(payload))
        raw = ws.recv()
        resp = json.loads(raw)

        if "error" in resp:
            err = resp["error"]
            raise RuntimeError(f"Engine error [{method}]: Code {err.get('code')} - {err.get('message')}")
        return resp.get("result") or {}

    def _fetch_object_layout(self, app_id: str, object_id: str) -> Dict[str, Any]:
        ws = self._ws_connect()
        try:
            r1 = self._rpc(ws, "OpenDoc", -1, [app_id], 1)
            doc_handle = r1.get("qReturn", {}).get("qHandle")
            if doc_handle is None:
                raise RuntimeError("OpenDoc não retornou handle de documento.")

            r2 = self._rpc(ws, "GetObject", doc_handle, [object_id], 2)
            obj_handle = r2.get("qReturn", {}).get("qHandle")
            if obj_handle is None:
                raise RuntimeError(f"GetObject não retornou handle para o objeto '{object_id}'. Verifique o ID.")

            r3 = self._rpc(ws, "GetLayout", obj_handle, [], 3)
            return r3.get("qLayout", {})
        finally:
            self._safe_close_ws(ws)

    def _safe_close_ws(self, ws: websocket.WebSocket):
        try:
            ws.close()
        except Exception:
            pass

    # ---------------------- extração de valor ----------------------
    @staticmethod
    def _parse_number(x: Any) -> Optional[float]:
        if x is None:
            return None
        if isinstance(x, (int, float)):
            return float(x)
        if isinstance(x, str):
            s = x.strip().replace(".", "").replace(",", ".") if "," in x and x.count(",") == 1 else x
            try:
                return float(s)
            except Exception:
                return None
        return None

    def _extract_value_from_layout(self, layout: Dict[str, Any]) -> Tuple[Optional[float], Optional[str]]:
        # 1) KPI nativo
        if isinstance(layout, dict) and ("qNum" in layout or "qText" in layout):
            return layout.get("qNum"), layout.get("qText")

        # 2) HyperCube
        qhc = layout.get("qHyperCube") or layout.get("qHyperCubeDef") or {}
        gtot = qhc.get("qGrandTotalRow")
        if gtot and isinstance(gtot, list) and gtot and isinstance(gtot[0], dict):
            return gtot[0].get("qNum"), gtot[0].get("qText")

        pages = qhc.get("qDataPages")
        if pages and isinstance(pages, list) and pages:
            try:
                cell = pages[0]["qMatrix"][0][0]
                return cell.get("qNum"), cell.get("qText")
            except Exception:
                pass

        # 3) Extensão Advanced-KPI
        prop = layout.get("prop") or {}
        for key in ("measure1", "measure2", "measure3", "measure4"):
            m = prop.get(key) or {}
            fx = m.get("fx")
            if fx:
                return self._parse_number(fx), str(fx)

        return None, None
