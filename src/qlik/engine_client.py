from __future__ import annotations

import json
import logging
import ssl
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd
import websocket

from configs.settings import Settings

logger = logging.getLogger("qlik.engine_client")


class QlikEngineError(RuntimeError):
    """Erro ao interagir com o Qlik Engine API."""


@dataclass
class QlikConnectionParams:
    host: str
    port: int
    xrfkey: str
    user_directory: str
    user_id: str
    client_cert: Path
    client_key: Path
    root_cert: Optional[Path]
    verify_cert: bool


class QlikEngineClient:
    """Cliente leve para QIX Engine via WebSocket."""

    def __init__(self, settings: Settings) -> None:
        if not settings.qlik_host:
            raise ValueError("QLIK_HOST must be configured")
        if not settings.qlik_client_cert or not settings.qlik_client_key:
            raise ValueError("QLIK_CLIENT_CERT and QLIK_CLIENT_KEY must be configured")

        user_dir = (settings.qlik_user_directory or "").strip()
        user_id = (settings.qlik_user_id or "").strip()
        if not user_dir or not user_id:
            raise ValueError("QLIK_USER_DIRECTORY and QLIK_USER_ID must be configured")

        self.params = QlikConnectionParams(
            host=settings.qlik_host,
            port=int(settings.qlik_port or 4747),
            xrfkey=settings.qlik_xrfkey or "ABCDEFG123456789",
            user_directory=user_dir,
            user_id=user_id,
            client_cert=Path(settings.qlik_client_cert),
            client_key=Path(settings.qlik_client_key),
            root_cert=Path(settings.qlik_root_cert) if settings.qlik_root_cert else None,
            verify_cert=bool(settings.qlik_verify_cert),
        )
        self._request_id = 0

    # --- helpers ---------------------------------------------------------
    def _headers(self) -> Dict[str, str]:
        return {
            "X-Qlik-User": f"UserDirectory={self.params.user_directory};UserId={self.params.user_id}",
            "X-Qlik-Xrfkey": self.params.xrfkey,
        }

    def _build_ssl_context(self) -> ssl.SSLContext:
        if self.params.verify_cert and self.params.root_cert:
            ctx = ssl.create_default_context(cafile=str(self.params.root_cert))
        elif self.params.verify_cert:
            ctx = ssl.create_default_context()
        else:
            ctx = ssl._create_unverified_context()
        ctx.load_cert_chain(certfile=str(self.params.client_cert), keyfile=str(self.params.client_key))
        return ctx

    def _connect(self, app_id: str) -> websocket.WebSocket:
        wss = f"wss://{self.params.host}:{self.params.port}/app/{app_id}?reloadUri=true&xrfkey={self.params.xrfkey}"
        try:
            ws = websocket.create_connection(
                wss, header=self._headers(), sslopt={"context": self._build_ssl_context()}
            )
            ws.recv()  # mensagem inicial
            return ws
        except Exception as exc:  # pragma: no cover - dependência externa
            raise QlikEngineError(f"Falha ao conectar ao Qlik Engine: {exc}") from exc

    def _send(self, ws: websocket.WebSocket, method: str, handle: int, params: Optional[Dict[str, Any]] = None) -> int:
        self._request_id += 1
        payload = {"jsonrpc": "2.0", "id": self._request_id, "method": method, "handle": handle, "params": params or {}}
        ws.send(json.dumps(payload))
        return self._request_id

    def _recv(self, ws: websocket.WebSocket) -> Dict[str, Any]:
        data = ws.recv()
        return json.loads(data)

    # --- API -------------------------------------------------------------
    def open_doc(self, ws: websocket.WebSocket, app_id: str) -> int:
        self._send(ws, "OpenDoc", -1, {"qDocName": app_id})
        res = self._recv(ws)
        handle = res.get("result", {}).get("qReturn", {}).get("qHandle")
        if handle is None:
            raise QlikEngineError(f"OpenDoc falhou: {res}")
        return int(handle)

    def get_object(self, ws: websocket.WebSocket, doc_handle: int, object_id: str) -> int:
        self._send(ws, "GetObject", doc_handle, {"qId": object_id})
        res = self._recv(ws)
        handle = res.get("result", {}).get("qReturn", {}).get("qHandle")
        if handle is None:
            raise QlikEngineError(f"GetObject falhou: {res}")
        return int(handle)

    def get_layout(self, ws: websocket.WebSocket, object_handle: int) -> Dict[str, Any]:
        self._send(ws, "GetLayout", object_handle, {})
        res = self._recv(ws)
        layout = res.get("result", {}).get("qLayout")
        if layout is None:
            raise QlikEngineError(f"GetLayout falhou: {res}")
        return layout

    def evaluate_expression(self, ws: websocket.WebSocket, doc_handle: int, expression: str) -> Dict[str, Any]:
        self._send(ws, "EvaluateEx", doc_handle, {"qExpression": expression})
        res = self._recv(ws)
        value = res.get("result", {}).get("qValue")
        if value is None:
            raise QlikEngineError(f"EvaluateEx falhou: {res}")
        return value

    def extract_hypercube(self, app_id: str, object_id: str) -> pd.DataFrame:
        ws = self._connect(app_id)
        try:
            doc_handle = self.open_doc(ws, app_id)
            obj_handle = self.get_object(ws, doc_handle, object_id)
            layout = self.get_layout(ws, obj_handle)
            cube = layout.get("qHyperCube") or {}

            dim_infos = cube.get("qDimensionInfo", []) or []
            meas_infos = cube.get("qMeasureInfo", []) or []
            dim_names = [d.get("qFallbackTitle", f"Dim_{i}") for i, d in enumerate(dim_infos)]
            meas_names = [m.get("qFallbackTitle", f"Measure_{i}") for i, m in enumerate(meas_infos)]
            columns = dim_names + meas_names

            rows = []
            for page in cube.get("qDataPages", []) or []:
                for row in page.get("qMatrix", []) or []:
                    parsed = []
                    for cell in row:
                        if isinstance(cell.get("qNum"), (int, float)) and not str(cell.get("qNum")).lower() == "nan":
                            parsed.append(cell.get("qNum"))
                        else:
                            parsed.append(cell.get("qText"))
                    rows.append(parsed)

            df = pd.DataFrame(rows, columns=columns)
            return df
        finally:
            try:
                ws.close()
            except Exception:
                pass
