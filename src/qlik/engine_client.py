from __future__ import annotations

import json
import logging
import os
import ssl
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

import pandas as pd
from websocket import WebSocket, WebSocketTimeoutException, create_connection

logger = logging.getLogger("qlik.engine_client")


def _to_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _clean_path(path: Optional[str]) -> Optional[str]:
    if not path:
        return None
    return os.path.expandvars(os.path.expanduser(path))


@dataclass
class QlikEngineSettings:
    """Configuração básica para falar com a Qlik Engine."""

    host: str
    port: int
    secure: bool
    user_directory: Optional[str]
    user_id: Optional[str]
    client_cert: Optional[str]
    client_key: Optional[str]
    root_ca: Optional[str]
    verify: bool

    @classmethod
    def from_env(cls) -> "QlikEngineSettings":
        host = os.getenv("QLIK_HOST") or os.getenv("QLIK_ENGINE_HOST") or "localhost"
        port = int(os.getenv("QLIK_PORT") or os.getenv("QLIK_ENGINE_PORT") or "4747")
        secure = _to_bool(os.getenv("QLIK_SECURE"), default=True)

        user_directory = os.getenv("QLIK_USER_DIRECTORY")
        user_id = os.getenv("QLIK_USER_ID")
        client_cert = os.getenv("QLIK_CLIENT_CERT")
        client_key = os.getenv("QLIK_CLIENT_KEY")
        root_ca = os.getenv("QLIK_ROOT_CERT") or os.getenv("QLIK_ROOT_CA")
        verify = _to_bool(os.getenv("QLIK_VERIFY_CERT"), default=False)

        return cls(
            host=host,
            port=port,
            secure=secure,
            user_directory=user_directory,
            user_id=user_id,
            client_cert=client_cert,
            client_key=client_key,
            root_ca=root_ca,
            verify=verify,
        )

    @classmethod
    def from_settings(cls, settings: Any) -> "QlikEngineSettings":
        """Cria configuração a partir do objeto Settings do app."""
        host = getattr(settings, "qlik_host", None) or "localhost"
        port = int(getattr(settings, "qlik_port", 4747))
        secure = True  # default para ws seguro
        verify = bool(getattr(settings, "qlik_verify_cert", False))

        return cls(
            host=host,
            port=port,
            secure=secure,
            user_directory=getattr(settings, "qlik_user_directory", None),
            user_id=getattr(settings, "qlik_user_id", None),
            client_cert=getattr(settings, "qlik_client_cert", None),
            client_key=getattr(settings, "qlik_client_key", None),
            root_ca=getattr(settings, "qlik_root_cert", None),
            verify=verify,
        )


class QlikEngineClient:
    """
    Cliente real para a Qlik Engine API (QIX) via WebSocket.

    Mantém interface compatível com o stub anterior utilizada pelo watcher e pelo
    semantic_snapshot, mas agora executa chamadas reais na Engine.
    """

    VISUAL_TYPES = [
        "kpi",
        "masterobject",
        "barchart",
        "combochart",
        "linechart",
        "piechart",
        "scatterplot",
        "table",
        "pivot-table",
        "treemap",
        "map",
        "gauge",
        "histogram",
        "distributionplot",
        "funnelchart",
        "waterfallchart",
    ]

    def __init__(
        self,
        settings: QlikEngineSettings | Any,
        *,
        objects_provider: Optional[Callable[[str], List[Dict[str, Any]]]] = None,
        wire_logging: bool = False,
        request_timeout: Optional[float] = None,
    ):
        if isinstance(settings, QlikEngineSettings):
            self.settings = settings
        else:
            self.settings = QlikEngineSettings.from_settings(settings)

        self._objects_provider = objects_provider
        self._wire_logging = bool(wire_logging)
        self._timeout = float(request_timeout or getattr(settings, "http_timeout", 45.0) or 45.0)

        self._closed = False
        self._current_app: Optional[str] = None
        self._doc_handle: Optional[int] = None
        self._ws: Optional[WebSocket] = None
        self._request_id = 0
        self._object_handles: Dict[str, int] = {}

        logger.info(
            "QlikEngineClient inicializado",
            extra={
                "host": self.settings.host,
                "port": self.settings.port,
                "secure": self.settings.secure,
                "user_directory": self.settings.user_directory,
                "user_id": self.settings.user_id,
            },
        )

    # ------------------------------------------------------------------
    # Factories
    # ------------------------------------------------------------------
    @classmethod
    def from_env(cls) -> "QlikEngineClient":
        """Factory usada pelo watcher: lê variáveis de ambiente e cria o cliente."""
        return cls(QlikEngineSettings.from_env())

    # ------------------------------------------------------------------
    # Utilidades internas
    # ------------------------------------------------------------------
    def _build_ws_url(self) -> str:
        scheme = "wss" if self.settings.secure else "ws"
        return f"{scheme}://{self.settings.host}:{self.settings.port}/app/engineData"

    def _build_headers(self) -> List[str]:
        headers: List[str] = []
        if self.settings.user_directory and self.settings.user_id:
            headers.append(
                f"X-Qlik-User: UserDirectory={self.settings.user_directory};"
                f"UserId={self.settings.user_id}"
            )
        # A Qlik Sense costuma validar Origin; usamos o host configurado.
        origin_host = self.settings.host or "localhost"
        headers.append(f"Origin: https://{origin_host}")
        return headers

    def _build_sslopt(self) -> Dict[str, Any]:
        sslopt: Dict[str, Any] = {}
        client_cert = _clean_path(self.settings.client_cert)
        client_key = _clean_path(self.settings.client_key)
        root_ca = _clean_path(self.settings.root_ca)

        if client_cert and client_key:
            sslopt["certfile"] = client_cert
            sslopt["keyfile"] = client_key

        if root_ca:
            sslopt["ca_certs"] = root_ca

        sslopt["cert_reqs"] = ssl.CERT_REQUIRED if self.settings.verify else ssl.CERT_NONE
        sslopt["check_hostname"] = bool(self.settings.verify)
        return sslopt

    def _ensure_connection(self) -> None:
        if self._closed:
            raise RuntimeError("QlikEngineClient já foi fechado.")
        if self._ws and self._ws.connected:
            return

        url = self._build_ws_url()
        headers = self._build_headers()
        sslopt = self._build_sslopt()

        self._ws = create_connection(url, header=headers, sslopt=sslopt, timeout=self._timeout)
        self._ws.settimeout(self._timeout)
        self._request_id = 0
        logger.info("Conexão WebSocket aberta com Qlik Engine", extra={"url": url})

    def _next_id(self) -> int:
        self._request_id += 1
        return self._request_id

    def _log_wire(self, direction: str, payload: str) -> None:
        if self._wire_logging:
            logger.debug("%s %s", direction, payload)

    def _recv_message(self) -> Dict[str, Any]:
        if not self._ws:
            raise RuntimeError("Conexão WebSocket não inicializada.")
        raw = self._ws.recv()
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="ignore")
        self._log_wire("<<", raw)
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            logger.debug("Mensagem JSON inválida recebida da engine: %s", raw)
            return {}

    def _wait_for_response(self, msg_id: int) -> Dict[str, Any]:
        deadline = time.time() + self._timeout
        while True:
            if time.time() > deadline:
                raise TimeoutError(f"Timeout aguardando resposta da Engine para id={msg_id}")
            try:
                message = self._recv_message()
            except WebSocketTimeoutException as exc:
                raise TimeoutError(f"Timeout aguardando resposta da Engine para id={msg_id}") from exc

            if not message:
                continue

            if message.get("id") == msg_id:
                if "error" in message:
                    err = message["error"]
                    raise RuntimeError(f"Qlik Engine error {err.get('code')}: {err.get('message')}")
                return message.get("result", {})

            # Eventos assíncronos são ignorados, mas mantidos no log para diagnóstico.
            if message.get("method"):
                logger.debug("Evento QIX recebido e ignorado: %s", message.get("method"))

    def _send_request(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        *,
        handle: Optional[int] = None,
    ) -> Dict[str, Any]:
        self._ensure_connection()
        msg_id = self._next_id()
        payload = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "method": method,
            "handle": -1 if handle is None else handle,
            "params": params or {},
        }
        serialized = json.dumps(payload, default=str)
        self._log_wire(">>", serialized)
        assert self._ws is not None  # para type checkers
        self._ws.send(serialized)
        return self._wait_for_response(msg_id)

    def _require_doc_handle(self) -> int:
        if self._doc_handle is None:
            raise RuntimeError("Nenhum documento aberto. Chame open_doc primeiro.")
        return self._doc_handle

    def _get_object_handle(self, object_id: str) -> int:
        if object_id in self._object_handles:
            return self._object_handles[object_id]
        result = self._send_request(
            "GetObject",
            {"qId": object_id},
            handle=self._require_doc_handle(),
        )
        handle = result.get("qReturn", {}).get("qHandle")
        if handle is None:
            raise RuntimeError(f"Engine não retornou handle para objeto {object_id}")
        self._object_handles[object_id] = handle
        return handle

    def _get_object_properties(self, object_id: str) -> Dict[str, Any]:
        handle = self._get_object_handle(object_id)
        result = self._send_request("GetProperties", {}, handle=handle)
        return result.get("qProp", {})

    def _get_hypercube_data(
        self,
        handle: int,
        *,
        width: int = 10,
        height: int = 10,
        path: str = "/qHyperCubeDef",
    ) -> List[Dict[str, Any]]:
        pages = [{"qLeft": 0, "qTop": 0, "qWidth": max(1, width), "qHeight": max(1, height)}]
        result = self._send_request(
            "GetHyperCubeData",
            {"qPath": path, "qPages": pages},
            handle=handle,
        )
        return result.get("qDataPages", [])

    def _extract_title_from_properties(self, props: Dict[str, Any]) -> Optional[str]:
        meta_def = props.get("qMetaDef") or {}
        if isinstance(meta_def, dict):
            title = meta_def.get("title") or meta_def.get("description")
            if title:
                return title
        if isinstance(props.get("title"), str):
            return props.get("title")
        return None

    def _extract_measure_definition(self, props: Dict[str, Any]) -> Optional[str]:
        hyper_def = props.get("qHyperCubeDef") or {}
        if not isinstance(hyper_def, dict):
            return None
        measures = hyper_def.get("qMeasures") or []
        if not measures:
            return None
        measure = measures[0] or {}

        qdef = measure.get("qDef")
        if isinstance(qdef, dict):
            if qdef.get("qDef"):
                return qdef["qDef"]
            if qdef.get("qLabelExpression"):
                return qdef["qLabelExpression"]
        elif isinstance(qdef, str) and qdef:
            return qdef

        library_id = measure.get("qLibraryId")
        if library_id:
            return f"library:{library_id}"
        return None

    def _extract_value_from_matrix(self, matrix: List[List[Dict[str, Any]]]) -> Dict[str, Any]:
        value = {"qText": None, "qNum": None}
        if matrix and matrix[0]:
            cell = matrix[0][0]
            if isinstance(cell, dict):
                value["qText"] = cell.get("qText")
                value["qNum"] = cell.get("qNum")
        return value

    # ------------------------------------------------------------------
    # ✅ NOVO: Seleções por painel / cenário
    # ------------------------------------------------------------------
    def clear_all(self) -> None:
        """Limpa todas as seleções do app atual (essencial entre cenários)."""
        self._send_request("ClearAll", {}, handle=self._require_doc_handle())

    def apply_selections(self, selections: List[Dict[str, Any]], *, clear_first: bool = False) -> None:
        """
        Aplica seleções (field + values) no app atual.

        selections: [{"field": "Instância", "values": ["1G", "2G"]}, ...]
        clear_first: se True, chama ClearAll antes de aplicar.
        """
        if not selections:
            return

        if clear_first:
            self.clear_all()

        doc_handle = self._require_doc_handle()

        for sel in selections:
            if not isinstance(sel, dict):
                continue

            field = sel.get("field")
            values = sel.get("values", [])

            if not field or not isinstance(values, list) or not values:
                continue

            # 1) GetField -> handle do campo
            field_res = self._send_request(
                "GetField",
                {"qFieldName": field, "qStateName": "$"},
                handle=doc_handle,
            )
            field_handle = field_res.get("qReturn", {}).get("qHandle")
            if field_handle is None:
                raise RuntimeError(f"Engine não retornou handle para o campo '{field}'")

            # 2) SelectValues -> seleciona valores no campo
            q_field_values = [{"qText": str(v)} for v in values]

            # params: qFieldValues, toggleMode, softLock
            self._send_request(
                "SelectValues",
                {
                    "qFieldValues": q_field_values,
                    "qToggleMode": False,
                    "qSoftLock": False,
                },
                handle=field_handle,
            )

    # ------------------------------------------------------------------
    # Métodos públicos usados no watcher / semantic snapshot
    # ------------------------------------------------------------------
    def list_kpi_objects(self, app_id: str) -> List[Dict[str, Any]]:
        """
        Retorna lista real de objetos visuais (KPIs e gráficos).
        """
        if self._closed:
            logger.warning("list_kpi_objects chamado com cliente fechado", extra={"app_id": app_id})
            return []

        if self._objects_provider:
            return self._objects_provider(app_id)

        self.open_doc(app_id)
        result = self._send_request(
            "GetObjects",
            {
                "qOptions": {
                    "qTypes": self.VISUAL_TYPES,
                    "qIncludeSessionObjects": False,
                    "qData": {"title": "/qMetaDef/title"},
                }
            },
            handle=self._require_doc_handle(),
        )
        items: List[Dict[str, Any]] = []
        if isinstance(result, dict):
            qlist = result.get("qList")
            if isinstance(qlist, dict):
                items = qlist.get("qItems", []) or []
            elif isinstance(qlist, list):
                items = qlist
            else:
                logger.warning(
                    "Formato inesperado em qList ao listar objetos",
                    extra={"app_id": app_id, "qList_type": type(qlist).__name__},
                )
        elif isinstance(result, list):
            items = result
        else:
            logger.warning(
                "Formato inesperado ao listar objetos",
                extra={"app_id": app_id, "result_type": type(result).__name__},
            )
        objects: List[Dict[str, Any]] = []

        for item in items:
            if not isinstance(item, dict):
                continue
            qinfo = item.get("qInfo", {})
            obj_id = qinfo.get("qId")
            obj_type = qinfo.get("qType")
            title = (item.get("qData") or {}).get("title") or (item.get("qMeta") or {}).get("title")
            definition: Optional[str] = None

            if not obj_id:
                continue

            try:
                props = self._get_object_properties(obj_id)
                definition = self._extract_measure_definition(props)
                if not title:
                    title = self._extract_title_from_properties(props)
            except Exception as exc:  # pragma: no cover - depende da Engine
                logger.debug("Falha ao obter propriedades de %s: %s", obj_id, exc)

            value: Optional[Dict[str, Any]] = None
            if obj_id and obj_type in {"kpi", "masterobject"}:
                try:
                    value = self.get_kpi_value(obj_id)
                except Exception as exc:  # pragma: no cover - integrações externas
                    logger.debug("Falha ao obter valor de KPI %s: %s", obj_id, exc)

            objects.append(
                {
                    "id": obj_id,
                    "type": obj_type,
                    "title": title,
                    "definition": definition,
                    "value": value,
                }
            )

        return objects

    def open_doc(self, app_id: str) -> None:
        """Abre app na Engine (mantém handle para operações subsequentes)."""
        if self._closed:
            raise RuntimeError("Cliente já foi fechado.")

        if self._current_app == app_id and self._doc_handle is not None:
            return

        try:
            result = self._send_request("OpenDoc", {"qDocName": app_id}, handle=-1)
        except RuntimeError as exc:
            if "1002" in str(exc):
                logger.info(
                    "App já aberto; tentando obter handle ativo",
                    extra={"app_id": app_id},
                )
                result = self._send_request("GetActiveDoc", {}, handle=-1)
            else:
                raise
        qreturn = result.get("qReturn", {})
        handle = qreturn.get("qHandle")
        if handle is None:
            raise RuntimeError(f"Engine não retornou handle ao abrir app {app_id}")

        self._doc_handle = handle
        self._current_app = app_id
        self._object_handles.clear()

        logger.info("App aberto na Engine", extra={"app_id": app_id, "doc_handle": handle})

    def evaluate_ex(self, expression_id: str) -> Dict[str, Any]:
        """Avalia uma expressão Qlik."""
        result = self._send_request(
            "EvaluateEx",
            {"qExpression": expression_id},
            handle=self._require_doc_handle(),
        )
        return result.get("qValue", {})

    def get_kpi_value(self, object_id: str) -> Dict[str, Any]:
        """Retorna valor atual do KPI."""
        handle = self._get_object_handle(object_id)
        layout = self.get_object_layout(object_id)

        hypercube = layout.get("qHyperCube") or {}
        value = {"id": object_id, "qText": None, "qNum": None}

        totals = hypercube.get("qGrandTotalRow") or []
        if totals:
            cell = totals[0]
            value["qText"] = cell.get("qText")
            value["qNum"] = cell.get("qNum")
        else:
            size = hypercube.get("qSize") or {}
            width = max(1, int(size.get("qcx") or 1))
            height = max(1, int(size.get("qcy") or 1))
            data_pages = self._get_hypercube_data(handle, width=width, height=height)
            if data_pages:
                matrix = data_pages[0].get("qMatrix") or []
                extracted = self._extract_value_from_matrix(matrix)
                value["qText"] = extracted.get("qText")
                value["qNum"] = extracted.get("qNum")

        if value["qText"] is None and hypercube.get("qDataPages"):
            matrix = hypercube["qDataPages"][0].get("qMatrix") or []
            extracted = self._extract_value_from_matrix(matrix)
            value["qText"] = extracted.get("qText")
            value["qNum"] = extracted.get("qNum")

        return value

    def get_object_layout(self, object_id: str) -> Dict[str, Any]:
        """Retorna layout JSON do objeto."""
        handle = self._get_object_handle(object_id)
        result = self._send_request("GetLayout", {}, handle=handle)
        return result.get("qLayout", {})

    # ------------------------------------------------------------------
    # Métodos auxiliares usados por scripts/tests manuais
    # ------------------------------------------------------------------
    def get_kpi_info(self, object_id: str) -> Dict[str, Any]:
        """Retorna título, expressão e valor de um KPI."""
        props = self._get_object_properties(object_id)
        layout = self.get_object_layout(object_id)
        value = self.get_kpi_value(object_id)

        title = (
            self._extract_title_from_properties(props)
            or (layout.get("qMeta") or {}).get("title")
            or layout.get("title")
        )
        expression = self._extract_measure_definition(props)

        friendly_value = value.get("qText")
        if friendly_value is None and value.get("qNum") is not None:
            friendly_value = value["qNum"]

        return {
            "id": object_id,
            "title": title,
            "expression": expression,
            "value": friendly_value,
            "raw_value": value,
        }

    def get_app_list(self) -> pd.DataFrame:
        """Obtém lista de apps acessíveis na Engine."""
        result = self._send_request("GetDocList", {}, handle=-1)
        apps = result.get("qDocList", []) or []
        return pd.DataFrame(apps)

    def get_layout(self) -> Dict[str, Any]:
        """Retorna layout do app aberto (atalho para GetAppLayout)."""
        result = self._send_request("GetAppLayout", {}, handle=self._require_doc_handle())
        return result.get("qLayout", {})

    # ------------------------------------------------------------------
    # Encerramento
    # ------------------------------------------------------------------
    def close(self) -> None:
        """Fecha a conexão WebSocket, se aberta."""
        if self._ws:
            try:
                self._ws.close()
            except Exception:
                pass
            self._ws = None
        self._closed = True
        self._current_app = None
        self._doc_handle = None
        self._object_handles.clear()
        logger.info("QlikEngineClient fechado")
