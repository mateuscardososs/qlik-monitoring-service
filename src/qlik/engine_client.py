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

    def __init__(self, settings: Settings, wire_logging: bool = False) -> None:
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
        self._validate_cert_files()
        self._request_id = 0
        self._ws: Optional[websocket.WebSocket] = None
        self._doc_handle: Optional[int] = None
        self._current_app_id: Optional[str] = None
        if wire_logging:
            websocket.enableTrace(True)

    # --- helpers ---------------------------------------------------------
    def _validate_cert_files(self) -> None:
        if not self.params.client_cert.is_file():
            raise FileNotFoundError(f"QLIK_CLIENT_CERT not found: {self.params.client_cert}")
        if not self.params.client_key.is_file():
            raise FileNotFoundError(f"QLIK_CLIENT_KEY not found: {self.params.client_key}")
        if self.params.verify_cert:
            if not self.params.root_cert:
                raise ValueError("QLIK_ROOT_CERT must be configured when QLIK_VERIFY_CERT is True")
            if not self.params.root_cert.is_file():
                raise FileNotFoundError(f"QLIK_ROOT_CERT not found: {self.params.root_cert}")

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

    def _build_ws_url(self, app_id: Optional[str]) -> str:
        target = "engine" if app_id is None else app_id
        return f"wss://{self.params.host}:{self.params.port}/app/{target}?xrfkey={self.params.xrfkey}"

    def _connect(self, app_id: Optional[str]) -> websocket.WebSocket:
        if app_id is not None and not str(app_id).strip():
            raise ValueError("app_id must be a non-empty string when opening a document")
        wss = self._build_ws_url(app_id)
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

    def _open_doc_rpc(self, ws: websocket.WebSocket, app_id: str) -> int:
        self._send(ws, "OpenDoc", -1, {"qDocName": app_id})
        res = self._recv(ws)
        if res.get("error"):
            raise QlikEngineError(f"OpenDoc falhou: {res.get('error')}")
        handle = res.get("result", {}).get("qReturn", {}).get("qHandle")
        if handle is None:
            raise QlikEngineError(f"OpenDoc falhou: {res}")
        return int(handle)

    def _set_active_session(self, ws: websocket.WebSocket, doc_handle: int, app_id: str) -> None:
        if self._ws and self._ws is not ws:
            try:
                self._ws.close()
            except Exception:
                pass
        self._ws = ws
        self._doc_handle = doc_handle
        self._current_app_id = app_id

    def _resolve_session(
        self, ws: Optional[websocket.WebSocket] = None, doc_handle: Optional[int] = None
    ) -> tuple[websocket.WebSocket, int]:
        resolved_ws = ws or self._ws
        resolved_handle = doc_handle if doc_handle is not None else self._doc_handle
        if resolved_ws is None or resolved_handle is None:
            raise QlikEngineError("Nenhum documento aberto. Chame open_doc primeiro ou forneça ws/doc_handle.")
        return resolved_ws, resolved_handle

    def _resolve_ws(self, ws: Optional[websocket.WebSocket] = None) -> websocket.WebSocket:
        resolved_ws = ws or self._ws
        if resolved_ws is None:
            raise QlikEngineError("Nenhuma conexão ativa. Chame open_doc primeiro ou forneça um websocket.")
        return resolved_ws

    def close(self) -> None:
        if self._ws:
            try:
                self._ws.close()
            except Exception:
                pass
        self._ws = None
        self._doc_handle = None
        self._current_app_id = None

    # --- API -------------------------------------------------------------
    def get_app_list(self) -> list[Dict[str, Any]]:
        ws = self._connect(app_id=None)
        try:
            self._send(ws, "GetDocList", -1, {})
            res = self._recv(ws)
            if res.get("error"):
                raise QlikEngineError(f"GetDocList falhou: {res.get('error')}")
            docs = res.get("result", {}).get("qDocList")
            if docs is None:
                raise QlikEngineError(f"GetDocList retornou payload inesperado: {res}")
            return [{"qDocId": doc.get("qDocId"), "qTitle": doc.get("qTitle")} for doc in docs]
        finally:
            try:
                ws.close()
            except Exception:
                pass

    def open_doc(self, app_id: str) -> int:
        if not app_id or not str(app_id).strip():
            raise ValueError("app_id deve ser fornecido para abrir um documento")
        ws = self._connect(app_id)
        try:
            doc_handle = self._open_doc_rpc(ws, app_id)
        except Exception:
            try:
                ws.close()
            except Exception:
                pass
            raise
        self._set_active_session(ws, doc_handle, app_id)
        return doc_handle

    def get_object(
        self,
        object_id: str,
        *,
        doc_handle: Optional[int] = None,
        ws: Optional[websocket.WebSocket] = None,
    ) -> int:
        if not object_id or not str(object_id).strip():
            raise ValueError("object_id deve ser fornecido")
        ws, resolved_handle = self._resolve_session(ws, doc_handle)
        self._send(ws, "GetObject", resolved_handle, {"qId": object_id})
        res = self._recv(ws)
        if res.get("error"):
            raise QlikEngineError(f"GetObject falhou: {res.get('error')}")
        handle = res.get("result", {}).get("qReturn", {}).get("qHandle")
        if handle is None:
            raise QlikEngineError(f"GetObject falhou: {res}")
        return int(handle)

    def get_layout(self, object_handle: int, *, ws: Optional[websocket.WebSocket] = None) -> Dict[str, Any]:
        ws = self._resolve_ws(ws)
        self._send(ws, "GetLayout", object_handle, {})
        res = self._recv(ws)
        if res.get("error"):
            raise QlikEngineError(f"GetLayout falhou: {res.get('error')}")
        layout = res.get("result", {}).get("qLayout")
        if layout is None:
            raise QlikEngineError(f"GetLayout falhou: {res}")
        return layout

    def evaluate_expression(
        self,
        expression: str,
        *,
        doc_handle: Optional[int] = None,
        ws: Optional[websocket.WebSocket] = None,
    ) -> Dict[str, Any]:
        if not expression or not str(expression).strip():
            raise ValueError("expression deve ser fornecido")
        ws, resolved_handle = self._resolve_session(ws, doc_handle)
        self._send(ws, "EvaluateEx", resolved_handle, {"qExpression": expression})
        res = self._recv(ws)
        if res.get("error"):
            raise QlikEngineError(f"EvaluateEx falhou: {res.get('error')}")
        value = res.get("result", {}).get("qValue")
        if value is None:
            raise QlikEngineError(f"EvaluateEx falhou: {res}")
        return value

    def extract_hypercube(self, app_id: str, object_id: str) -> pd.DataFrame:
        # Reutiliza conexão atual quando já há um documento aberto para o mesmo app
        reuse_active = (
            self._ws is not None and self._doc_handle is not None and self._current_app_id == app_id
        )
        ws = self._ws if reuse_active else self._connect(app_id)
        close_after = not reuse_active

        try:
            doc_handle = self._doc_handle if reuse_active else self._open_doc_rpc(ws, app_id)
            obj_handle = self.get_object(object_id, doc_handle=doc_handle, ws=ws)
            layout = self.get_layout(obj_handle, ws=ws)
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
            if close_after:
                try:
                    ws.close()
                except Exception:
                    pass
