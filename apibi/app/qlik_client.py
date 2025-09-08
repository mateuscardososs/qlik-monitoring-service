# app/qlik_client.py
from __future__ import annotations

import json
import os
import ssl
import uuid
from typing import Optional, Tuple, Any, Dict

import websocket  # websocket-client


class QlikClient:
    """
    Cliente Qlik. Por padrão usa modo MOCK (QLIK_MOCK=1) pra testes.
    Para usar o Qlik real, defina QLIK_MOCK=0 no .env e configure os certificados.
    """

    def __init__(
        self,
        host: str,
        virtual_proxy: str = "",
        cert_root: str = "",
        cert_client: str = "",
        cert_key: str = "",
        xqlik_user: str = "",
        force_mock: Optional[bool] = None,
    ):
        self.host = host.strip()
        self.virtual_proxy = (virtual_proxy or "").strip("/")

        # caminhos dos certs
        self.cert_root = cert_root
        self.cert_client = cert_client
        self.cert_key = cert_key

        # ex.: "REMOVIDO_QLIK_XQLIK_USER"
        self.xqlik_user = xqlik_user or ""

        # controla modo mock
        if force_mock is None:
            self.mock = str(os.getenv("QLIK_MOCK", "1")).lower() in ("1", "true", "yes")
        else:
            self.mock = bool(force_mock)

    # ----------------------------- Público -----------------------------

    def get_kpi_value(
        self, app_id: str, object_id: str, sheet_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Retorna o valor do KPI (object_id) dentro do app (app_id).
        Se MOCK, devolve valor fixo; se real, consulta Engine API via WebSocket.
        """
        if self.mock:
            return {"name": object_id, "value": 123.45}

        layout = self._fetch_object_layout(app_id=app_id, object_id=object_id)
        value, text = self._extract_value_from_layout(layout)
        return {"name": object_id, "value": value, "text": text}

    # ----------------------------- Interno -----------------------------

    def _engine_ws_url(self) -> Tuple[str, Dict[str, str]]:
        """
        Monta a URL do WebSocket do Engine e os headers necessários.
        Via proxy: wss://host/<proxy>/app/engineData
        Sem proxy: wss://host:4747/app/engineData
        """
        xrfkey = uuid.uuid4().hex[:16]
        if self.virtual_proxy:
            url = f"wss://{self.host}/{self.virtual_proxy}/app/engineData?Xrfkey={xrfkey}"
            origin = f"https://{self.host}"
        else:
            url = f"wss://{self.host}:4747/app/engineData?Xrfkey={xrfkey}"
            origin = f"https://{self.host}"

        headers = {
            # obrigatórios para o proxy/engine
            "X-Qlik-Xrfkey": xrfkey,
            "Origin": origin,
        }
        if self.xqlik_user:
            headers["X-Qlik-User"] = self.xqlik_user

        return url, headers

    def _ssl_opts(self) -> Dict[str, Any]:
        """
        Define opções SSL com client cert, key e CA.
        """
        # validação básica de caminhos
        for p in (self.cert_root, self.cert_client, self.cert_key):
            if p and not os.path.exists(p):
                raise FileNotFoundError(f"Certificado/Chave não encontrado: {p}")

        ssl_context = ssl.create_default_context(
            purpose=ssl.Purpose.SERVER_AUTH, cafile=self.cert_root or None
        )
        if self.cert_client and self.cert_key:
            ssl_context.load_cert_chain(certfile=self.cert_client, keyfile=self.cert_key)

        # força TLS moderno
        ssl_context.minimum_version = ssl.TLSVersion.TLSv1_2
        return {"sslopt": {"context": ssl_context}}

    def _ws_connect(self) -> websocket.WebSocket:
        url, headers = self._engine_ws_url()
        opts = self._ssl_opts()
        # websocket-client aceita headers como lista "Header: valor"
        header_list = [f"{k}: {v}" for k, v in headers.items()]
        ws = websocket.create_connection(url, header=header_list, **opts)
        return ws

    def _rpc(self, ws: websocket.WebSocket, method: str, handle: int, params: Any, _id: int) -> Dict[str, Any]:
        """
        Envia uma chamada JSON-RPC para o Engine.
        """
        payload = {"method": method, "handle": handle, "params": params, "id": _id, "jsonrpc": "2.0"}
        ws.send(json.dumps(payload))
        raw = ws.recv()
        resp = json.loads(raw)

        if "error" in resp:
            raise RuntimeError(f"Engine error [{method}]: {resp['error']}")
        return resp.get("result") or {}

    def _fetch_object_layout(self, app_id: str, object_id: str) -> Dict[str, Any]:
        """
        Abre o app, obtém o handle do objeto e pede o layout.
        """
        ws = self._ws_connect()
        try:
            # 1) Abrir documento (handle global = -1)
            r1 = self._rpc(ws, "OpenDoc", -1, [app_id], 1)
            doc_handle = r1.get("qReturn", {}).get("qHandle", 1)

            # 2) Pegar objeto (retorna handle do objeto)
            r2 = self._rpc(ws, "GetObject", doc_handle, [object_id], 2)
            obj_handle = r2.get("qReturn", {}).get("qHandle")
            if obj_handle is None:
                raise RuntimeError("GetObject não retornou handle do objeto.")

            # 3) Pegar layout do objeto
            r3 = self._rpc(ws, "GetLayout", obj_handle, [], 3)
            layout = r3.get("qLayout", {})
            return layout
        finally:
            try:
                ws.close()
            except Exception:
                pass

    def _extract_value_from_layout(self, layout: Dict[str, Any]) -> Tuple[Optional[float], Optional[str]]:
        """
        Tenta extrair o número principal (qNum) e o texto (qText) de um KPI.
        Faz fallback para hiper-cubo quando necessário.
        """
        # KPI costuma expor diretamente:
        if "qNum" in layout or "qText" in layout:
            return layout.get("qNum"), layout.get("qText")

        # Fallback: olhar o HyperCube
        qhc = layout.get("qHyperCube") or layout.get("qHyperCubeDef") or {}
        # total geral
        gtot = qhc.get("qGrandTotalRow")
        if gtot and isinstance(gtot, list) and gtot and isinstance(gtot[0], dict):
            num = gtot[0].get("qNum")
            txt = gtot[0].get("qText")
            return num, txt

        # data pages (matriz)
        pages = qhc.get("qDataPages")
        if pages and isinstance(pages, list) and pages:
            try:
                cell = pages[0]["qMatrix"][0][0]
                return cell.get("qNum"), cell.get("qText")
            except Exception:
                pass

        # não achou nada
        return None, None
