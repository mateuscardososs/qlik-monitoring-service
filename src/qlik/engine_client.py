from __future__ import annotations

import json
import logging
import math
import os
import re
import ssl
import time
from collections import Counter
from difflib import get_close_matches
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlencode

import pandas as pd
from websocket import WebSocket, WebSocketTimeoutException, create_connection

logger = logging.getLogger("qlik.engine_client")
SET_ANALYSIS_RE = re.compile(r"\{\s*<")
BRACKET_FIELD_RE = re.compile(r"\[([^\]]+)\]")
TEMP_FIELD_RE = re.compile(r"(data|date|ano|year|mes|m[eê]s|month|cria|inicio|fatur)", re.IGNORECASE)
SELECTED_FIELD_STATES = {"S", "L", "XS", "XL"}


class QlikSelectionError(RuntimeError):
    """A configured field/value could not be kept selected in the Qlik app."""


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
    """Configuração básica para falar com a Qlik Engine (QIX)."""

    host: str
    port: int
    secure: bool

    # auth via header X-Qlik-User (em ambientes com proxy/virtual proxy)
    user_directory: Optional[str]
    user_id: Optional[str]

    # certificados (mTLS) típico do 4747
    client_cert: Optional[str]
    client_key: Optional[str]
    root_ca: Optional[str]
    verify: bool

    # opcional: xrfkey (útil para alguns proxies / endpoints)
    xrfkey: Optional[str]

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

        xrfkey = os.getenv("QLIK_XRFKEY") or os.getenv("QLIK_ENGINE_XRFKEY")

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
            xrfkey=xrfkey,
        )

    @classmethod
    def from_settings(cls, settings: Any) -> "QlikEngineSettings":
        host = getattr(settings, "qlik_host", None) or "localhost"
        port = int(getattr(settings, "qlik_port", 4747))
        secure = True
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
            xrfkey=getattr(settings, "qlik_xrfkey", None),
        )


class QlikEngineClient:
    """
    Cliente real para Qlik Engine API (QIX) via WebSocket.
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
    KPI_TYPES = {"kpi"}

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
            timeout_base = None
        else:
            self.settings = QlikEngineSettings.from_settings(settings)
            timeout_base = settings

        self._objects_provider = objects_provider
        self._wire_logging = bool(wire_logging)
        self._timeout = float(request_timeout or getattr(timeout_base, "http_timeout", 45.0) or 45.0)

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

    @classmethod
    def from_env(cls) -> "QlikEngineClient":
        return cls(QlikEngineSettings.from_env())

    # -----------------------------
    # Internals
    # -----------------------------
    def _build_ws_url(self) -> str:
        scheme = "wss" if self.settings.secure else "ws"
        base = f"{scheme}://{self.settings.host}:{self.settings.port}/app/engineData"

        # alguns ambientes exigem xrfkey no querystring (ou aceitam)
        if self.settings.xrfkey:
            qs = urlencode({"xrfkey": self.settings.xrfkey})
            return f"{base}?{qs}"
        return base

    def _build_headers(self) -> List[str]:
        headers: List[str] = []

        if self.settings.user_directory and self.settings.user_id:
            headers.append(
                f"X-Qlik-User: UserDirectory={self.settings.user_directory};UserId={self.settings.user_id}"
            )

        # se usar xrfkey, alguns proxies pedem header também
        if self.settings.xrfkey:
            headers.append(f"X-Qlik-Xrfkey: {self.settings.xrfkey}")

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

            if message.get("method"):
                logger.debug("Evento QIX recebido e ignorado: %s", message.get("method"))

    def _send_request(
        self,
        method: str,
        params: Optional[Any] = None,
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
        assert self._ws is not None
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

    def _get_hypercube_pivot_data(
        self,
        handle: int,
        *,
        width: int = 10,
        height: int = 10,
        path: str = "/qHyperCubeDef",
    ) -> List[Dict[str, Any]]:
        pages = [{"qLeft": 0, "qTop": 0, "qWidth": max(1, width), "qHeight": max(1, height)}]
        result = self._send_request(
            "GetHyperCubePivotData",
            {"qPath": path, "qPages": pages},
            handle=handle,
        )
        return result.get("qDataPages") or result.get("qPivotDataPages") or []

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

    def get_available_field_names(self, *, include_sys_vars: bool = False) -> List[str]:
        result = self._send_request(
            "GetTablesAndKeys",
            [
                {"qcx": 1000, "qcy": 1000},
                {"qcx": 0, "qcy": 0},
                30,
                False,
                include_sys_vars,
                False,
            ],
            handle=self._require_doc_handle(),
        )

        field_names: List[str] = []
        seen: set[str] = set()
        for table in result.get("qtr") or []:
            if not isinstance(table, dict):
                continue
            for field in table.get("qFields") or []:
                if not isinstance(field, dict):
                    continue
                field_name = field.get("qName")
                if not isinstance(field_name, str):
                    continue
                normalized = field_name.strip()
                if normalized and normalized not in seen:
                    seen.add(normalized)
                    field_names.append(normalized)

        field_names.sort(key=str.lower)
        return field_names

    def get_available_fields(self, *, include_sys_vars: bool = False) -> List[Dict[str, Any]]:
        """Return field metadata exposed by GetTablesAndKeys for the open app."""
        result = self._send_request(
            "GetTablesAndKeys",
            [
                {"qcx": 1000, "qcy": 1000},
                {"qcx": 0, "qcy": 0},
                30,
                False,
                include_sys_vars,
                False,
            ],
            handle=self._require_doc_handle(),
        )

        fields_by_name: Dict[str, Dict[str, Any]] = {}
        for table in result.get("qtr") or []:
            if not isinstance(table, dict):
                continue
            table_name = str(table.get("qName") or "").strip()
            for field in table.get("qFields") or []:
                if not isinstance(field, dict):
                    continue
                name = str(field.get("qName") or "").strip()
                if not name:
                    continue

                tags = [str(tag) for tag in (field.get("qTags") or []) if str(tag).strip()]
                distinct_count = next(
                    (
                        field.get(key)
                        for key in ("qCardinal", "qNoOfDistinctValues", "qDistinctValues")
                        if isinstance(field.get(key), int)
                    ),
                    None,
                )
                item = fields_by_name.setdefault(
                    name,
                    {
                        "name": name,
                        "distinct_count": distinct_count,
                        "tags": [],
                        "type": None,
                        "tables": [],
                    },
                )
                if item["distinct_count"] is None and distinct_count is not None:
                    item["distinct_count"] = distinct_count
                for tag in tags:
                    if tag not in item["tags"]:
                        item["tags"].append(tag)
                if table_name and table_name not in item["tables"]:
                    item["tables"].append(table_name)

        for item in fields_by_name.values():
            normalized_tags = {tag.casefold() for tag in item["tags"]}
            if "$date" in normalized_tags or "$timestamp" in normalized_tags:
                item["type"] = "date"
            elif "$numeric" in normalized_tags or "$integer" in normalized_tags:
                item["type"] = "numeric"
            elif "$text" in normalized_tags or "$ascii" in normalized_tags:
                item["type"] = "text"

            technical_name = item["name"]
            display_name = technical_name
            for table_name in sorted(item["tables"], key=len, reverse=True):
                prefix = f"{table_name} "
                if display_name.casefold().startswith(prefix.casefold()):
                    display_name = display_name[len(prefix) :]
                    break
            namespace, separator, candidate = display_name.partition(" ")
            if separator and namespace[:1].isupper() and re.search(r"(?<=[a-zà-ÿ])(?=[A-ZÀ-Ý])", candidate):
                display_name = candidate
            display_name = re.sub(r"[_-]+", " ", display_name)
            display_name = re.sub(r"(?<=[a-zà-ÿ0-9])(?=[A-ZÀ-Ý])", " ", display_name)
            display_name = re.sub(r"\s+", " ", display_name).strip() or technical_name
            item["technical_name"] = technical_name
            item["display_name"] = display_name[0].upper() + display_name[1:] if display_name else technical_name

        return sorted(fields_by_name.values(), key=lambda item: item["name"].casefold())

    def get_field_values(
        self,
        field_name: str,
        *,
        limit: int = 200,
        search: str = "",
        max_scan: int = 100_000,
    ) -> Dict[str, Any]:
        """List real qText values for a field without changing app selections."""
        normalized_field = str(field_name or "").strip()
        if not normalized_field:
            raise ValueError("Field name is required")
        limit = max(1, min(int(limit), 1000))
        max_scan = max(limit, int(max_scan))
        search_term = str(search or "").strip().casefold()
        session_object_id: Optional[str] = None

        definition = {
            "qProp": {
                "qInfo": {"qType": "admin-field-values"},
                "qListObjectDef": {
                    "qStateName": "$",
                    "qDef": {
                        "qFieldDefs": [normalized_field],
                        "qSortCriterias": [{"qSortByAscii": 1}],
                    },
                    "qInitialDataFetch": [{"qTop": 0, "qLeft": 0, "qHeight": 1, "qWidth": 1}],
                },
            }
        }

        try:
            created = self._send_request("CreateSessionObject", definition, handle=self._require_doc_handle())
            list_handle = (created.get("qReturn") or {}).get("qHandle")
            if list_handle is None:
                raise RuntimeError("Engine did not return a handle for the field list")

            layout = self._send_request("GetLayout", {}, handle=list_handle).get("qLayout", {})
            session_object_id = (layout.get("qInfo") or {}).get("qId")
            list_object = layout.get("qListObject") or {}
            cells, total, scanned, truncated = self._get_list_object_cells(
                list_handle,
                list_object=list_object,
                max_scan=max_scan,
                stop_after_matches=limit,
                search_term=search_term,
            )
            values = [
                {
                    "text": str(cell.get("qText") or ""),
                    "num": cell.get("qNum"),
                    "state": cell.get("qState"),
                    "elem_number": cell.get("qElemNumber"),
                }
                for cell in cells[:limit]
            ]

            return {
                "field": normalized_field,
                "values": values,
                "total_distinct": total or None,
                "scanned": scanned,
                "truncated": truncated,
            }
        finally:
            self._destroy_session_object_if_possible(session_object_id)

    def _get_list_object_cells(
        self,
        list_handle: int,
        *,
        list_object: Dict[str, Any],
        max_scan: int = 100_000,
        stop_after_matches: Optional[int] = None,
        search_term: str = "",
    ) -> tuple[List[Dict[str, Any]], int, int, bool]:
        total = int(((list_object.get("qSize") or {}).get("qcy")) or 0)
        normalized_search = str(search_term or "").casefold()
        matched_cells: List[Dict[str, Any]] = []
        scanned = 0
        page_size = 1000

        while scanned < max_scan and (total <= 0 or scanned < total):
            height = min(page_size, max_scan - scanned)
            page_result = self._send_request(
                "GetListObjectData",
                {
                    "qPath": "/qListObjectDef",
                    "qPages": [{"qTop": scanned, "qLeft": 0, "qHeight": height, "qWidth": 1}],
                },
                handle=list_handle,
            )
            rows = [
                row
                for page in (page_result.get("qDataPages") or [])
                if isinstance(page, dict)
                for row in (page.get("qMatrix") or [])
                if isinstance(row, list)
            ]
            if not rows:
                break

            for row in rows:
                cell = row[0] if row and isinstance(row[0], dict) else None
                if not isinstance(cell, dict):
                    continue
                if normalized_search and normalized_search not in str(cell.get("qText") or "").casefold():
                    continue
                matched_cells.append(cell)
                if stop_after_matches and len(matched_cells) >= stop_after_matches:
                    break

            scanned += len(rows)
            if (stop_after_matches and len(matched_cells) >= stop_after_matches) or len(rows) < height:
                break

        truncated = bool((total and scanned < total) or (not total and scanned >= max_scan))
        return matched_cells, total, scanned, truncated

    def log_field_name_diagnostics(self, search_terms: Optional[List[str]] = None) -> None:
        terms = [term for term in (search_terms or []) if isinstance(term, str) and term.strip()]
        try:
            field_names = self.get_available_field_names()
        except Exception as exc:
            logger.warning("Falha ao listar campos disponiveis no app: %s", exc)
            return

        logger.info("Campos Qlik disponiveis encontrados total=%s", len(field_names))
        if field_names:
            logger.info("Campos Qlik disponiveis: %s", field_names)

        for term in terms:
            normalized_term = term.strip()
            if not normalized_term:
                continue

            exact_matches = [field for field in field_names if field.lower() == normalized_term.lower()]
            token_parts = [part.lower() for part in normalized_term.replace("-", " ").split() if part.strip()]
            likely_matches = [
                field
                for field in field_names
                if field.lower() != normalized_term.lower()
                and (
                    normalized_term.lower() in field.lower()
                    or field.lower() in normalized_term.lower()
                    or all(token in field.lower() for token in token_parts)
                )
            ]
            fuzzy_matches = get_close_matches(normalized_term, field_names, n=10, cutoff=0.5)

            deduped_likely: List[str] = []
            seen_matches: set[str] = set()
            for candidate in likely_matches + fuzzy_matches:
                if candidate not in seen_matches:
                    seen_matches.add(candidate)
                    deduped_likely.append(candidate)

            logger.info(
                "Diagnostico de campos termo=%s exact_matches=%s likely_matches=%s",
                normalized_term,
                exact_matches,
                deduped_likely,
            )

    def _extract_object_type(self, layout: Dict[str, Any], props: Dict[str, Any]) -> Optional[str]:
        for container in (layout, props):
            if not isinstance(container, dict):
                continue
            qinfo = container.get("qInfo") or {}
            qtype = qinfo.get("qType")
            if isinstance(qtype, str) and qtype.strip():
                return qtype.strip()
        visualization = props.get("visualization")
        if isinstance(visualization, str) and visualization.strip():
            return visualization.strip()
        return None

    def _extract_dimension_definitions(self, props: Dict[str, Any]) -> List[Dict[str, Any]]:
        hyper_def = props.get("qHyperCubeDef") or {}
        if not isinstance(hyper_def, dict):
            return []
        return [item for item in (hyper_def.get("qDimensions") or []) if isinstance(item, dict)]

    def _extract_measure_definitions(self, props: Dict[str, Any]) -> List[Dict[str, Any]]:
        hyper_def = props.get("qHyperCubeDef") or {}
        if not isinstance(hyper_def, dict):
            return []
        return [item for item in (hyper_def.get("qMeasures") or []) if isinstance(item, dict)]

    def _serialize_dimension_info(self, info: Dict[str, Any], fallback_def: Dict[str, Any], index: int) -> Dict[str, Any]:
        field_defs = (
            info.get("qGroupFieldDefs")
            or ((fallback_def.get("qDef") or {}).get("qFieldDefs") if isinstance(fallback_def.get("qDef"), dict) else None)
            or []
        )
        fallback_title = (
            info.get("qFallbackTitle")
            or ((fallback_def.get("qDef") or {}).get("qFieldLabels") or [None])[0]
            or (field_defs[0] if field_defs else None)
            or f"dimension_{index + 1}"
        )
        return {
            "index": index,
            "title": fallback_title,
            "field_defs": field_defs,
            "tags": info.get("qTags") or [],
        }

    def _serialize_measure_info(self, info: Dict[str, Any], fallback_def: Dict[str, Any], index: int) -> Dict[str, Any]:
        qdef = fallback_def.get("qDef") if isinstance(fallback_def, dict) else {}
        if not isinstance(qdef, dict):
            qdef = {}
        fallback_title = (
            info.get("qFallbackTitle")
            or qdef.get("qLabel")
            or qdef.get("qDef")
            or f"measure_{index + 1}"
        )
        return {
            "index": index,
            "title": fallback_title,
            "expression": qdef.get("qDef"),
            "label_expression": qdef.get("qLabelExpression"),
            "tags": info.get("qTags") or [],
        }

    def _serialize_matrix_cell(self, cell: Any) -> Dict[str, Any]:
        if not isinstance(cell, dict):
            return {"text": None, "num": None}
        return {
            "text": cell.get("qText"),
            "num": cell.get("qNum"),
            "state": cell.get("qState"),
            "elem_number": cell.get("qElemNumber"),
        }

    def _serialize_matrix_rows(
        self,
        matrix: List[List[Dict[str, Any]]],
        columns: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for row in matrix:
            record: Dict[str, Any] = {}
            for index, cell in enumerate(row):
                title = columns[index]["title"] if index < len(columns) else f"column_{index + 1}"
                record[title] = self._serialize_matrix_cell(cell)
            rows.append(record)
        return rows

    def _node_display_text(self, node: Dict[str, Any]) -> str:
        text = str(node.get("qText") or "").strip()
        if text:
            return text
        if str(node.get("qType") or "").upper() == "T":
            return "Totais"
        return "-"

    def _flatten_pivot_nodes(self, nodes: List[Dict[str, Any]], prefix: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        path = list(prefix or [])
        leaves: List[Dict[str, Any]] = []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            label = self._node_display_text(node)
            next_path = path + [label]
            sub_nodes = node.get("qSubNodes") or []
            if isinstance(sub_nodes, list) and sub_nodes:
                leaves.extend(self._flatten_pivot_nodes(sub_nodes, next_path))
                continue
            leaf_label = " / ".join([part for part in next_path if part and part != "-"]) or label
            leaves.append({"label": leaf_label, "path": next_path, "raw": node})
        return leaves

    def _normalize_pivot_leaf_labels(self, leaves: List[Dict[str, Any]]) -> List[str]:
        """
        Em pivots o topo/esquerda podem vir como árvore multinível.
        Preferimos o último segmento (mais legível), e só usamos o caminho completo
        quando o último segmento colide entre colunas/linhas.
        """
        normalized_parts: List[List[str]] = []
        for leaf in leaves:
            path = leaf.get("path") if isinstance(leaf, dict) else None
            if not isinstance(path, list):
                path = []
            parts = [str(part).strip() for part in path if str(part).strip() and str(part).strip() != "-"]
            if not parts:
                fallback = str(leaf.get("label") if isinstance(leaf, dict) else "").strip() or "-"
                parts = [fallback]
            normalized_parts.append(parts)

        last_labels = [parts[-1] for parts in normalized_parts if parts]
        collisions = {label for label, count in Counter(last_labels).items() if count > 1}

        labels: List[str] = []
        for parts in normalized_parts:
            leaf_label = parts[-1]
            if leaf_label in collisions and len(parts) > 1:
                labels.append(" / ".join(parts))
            else:
                labels.append(leaf_label)
        return labels

    def _extract_pivot_table_rows(
        self,
        pivot_pages: List[Dict[str, Any]],
        row_header_title: str,
    ) -> Dict[str, Any]:
        if not pivot_pages:
            return {"column_headers": [], "row_headers": [], "rows": []}

        page = pivot_pages[0]
        left_nodes = page.get("qLeft") or []
        top_nodes = page.get("qTop") or []
        data_grid = page.get("qData") or []

        left_leaves = self._flatten_pivot_nodes(left_nodes if isinstance(left_nodes, list) else [])
        top_leaves = self._flatten_pivot_nodes(top_nodes if isinstance(top_nodes, list) else [])
        column_headers = self._normalize_pivot_leaf_labels(top_leaves)
        row_headers = self._normalize_pivot_leaf_labels(left_leaves)

        rows: List[Dict[str, Any]] = []
        for row_index, row_cells in enumerate(data_grid):
            if not isinstance(row_cells, list):
                continue
            row_label = row_headers[row_index] if row_index < len(row_headers) else f"linha_{row_index + 1}"
            row_record: Dict[str, Any] = {row_header_title: {"text": row_label, "num": None}}
            for col_index, cell in enumerate(row_cells):
                col_label = column_headers[col_index] if col_index < len(column_headers) else f"coluna_{col_index + 1}"
                row_record[col_label] = self._serialize_matrix_cell(cell)
            rows.append(row_record)

        return {
            "column_headers": column_headers,
            "row_headers": row_headers,
            "rows": rows,
        }

    # ------------------------------------------------------------------
    # ✅ Seleções
    # ------------------------------------------------------------------
    def clear_all(self) -> None:
        """Limpa todas as seleções do app atual."""
        logger.info("Limpando selecoes do app atual")
        self._send_request("ClearAll", {}, handle=self._require_doc_handle())

    def _destroy_session_object_if_possible(self, object_id: Optional[str]) -> None:
        if not object_id:
            return
        try:
            self._send_request("DestroySessionObject", {"qId": object_id}, handle=self._require_doc_handle())
        except Exception:
            logger.debug("Falha ao destruir session object qId=%s", object_id)

    def get_current_selections(self) -> List[Dict[str, Any]]:
        def _normalize(items: Any) -> List[Dict[str, Any]]:
            output: List[Dict[str, Any]] = []
            for item in (items or []):
                if not isinstance(item, dict):
                    continue
                output.append(
                    {
                        "field": item.get("qField"),
                        "selected_count": item.get("qSelectedCount"),
                        "selected_text": item.get("qSelected"),
                    }
                )
            return output

        def _via_selection_session_object(definition: Dict[str, Any], label: str) -> Optional[List[Dict[str, Any]]]:
            session_id: Optional[str] = None
            try:
                result = self._send_request(
                    "CreateSessionObject",
                    {"qProp": definition},
                    handle=self._require_doc_handle(),
                )
                handle = (result.get("qReturn") or {}).get("qHandle")
                if handle is None:
                    return []
                layout = self._send_request("GetLayout", {}, handle=handle).get("qLayout", {})
                session_id = ((layout.get("qInfo") or {}).get("qId")) if isinstance(layout, dict) else None
                selections = ((layout.get("qSelectionObject") or {}).get("qSelections")) or []
                return _normalize(selections)
            except Exception as exc:
                logger.debug("%s falhou: %s", label, exc)
                return None
            finally:
                self._destroy_session_object_if_possible(session_id)

        # 1) Preferencia: método direto do Doc quando disponível
        try:
            direct = self._send_request("GetCurrentSelections", {"qStateName": "$"}, handle=self._require_doc_handle())
            selections = ((direct.get("qSelectionObject") or {}).get("qSelections")) or direct.get("qSelections") or []
            return _normalize(selections)
        except Exception as exc:
            logger.debug("GetCurrentSelections direto falhou: %s", exc)

        # 2) Fallback: session object qSelectionObjectDef (forma estrita)
        strict = _via_selection_session_object(
            {
                "qInfo": {"qType": "CurrentSelections"},
                "qSelectionObjectDef": {"qStateName": "$"},
            },
            "CreateSessionObject(CurrentSelections)",
        )
        if strict is not None:
            return strict

        # 3) Fallback compatibilidade: forma antiga
        compat = _via_selection_session_object(
            {"qInfo": {"qType": "tmp-selection-object"}, "qSelectionObjectDef": {}},
            "CreateSessionObject(tmp-selection-object)",
        )
        return compat if compat is not None else []

    def _log_selection_diagnostics_after_filter(self, field: str, values: List[Any], state_name: str) -> None:
        try:
            selections = self.get_current_selections()
        except Exception as exc:
            logger.warning("Falha ao ler selecoes atuais apos filtro field=%s: %s", field, exc)
            return

        normalized_field = str(field or "").strip().lower()
        target = None
        for item in selections:
            if str(item.get("field") or "").strip().lower() == normalized_field:
                target = item
                break

        logger.info(
            "Selection state after filter state=%s field=%s expected_values=%s target_field_selected=%s target_selection=%s all_selections=%s",
            state_name,
            field,
            values,
            bool(target),
            target,
            selections,
        )
        tracked_fields = [
            value.strip()
            for value in str(
                os.getenv(
                    "DIAG_TRACK_FIELDS",
                    "Projeto,Worklog anoReportado,Worklog mesReportado",
                )
            ).split(",")
            if value.strip()
        ]
        active_by_tracked: Dict[str, Any] = {}
        for tracked in tracked_fields:
            tracked_norm = tracked.lower()
            match = None
            for item in selections:
                if str(item.get("field") or "").strip().lower() == tracked_norm:
                    match = item
                    break
            active_by_tracked[tracked] = {"active": bool(match), "selection": match}
        logger.info(
            "Selection tracked fields state=%s field=%s tracked=%s",
            state_name,
            field,
            active_by_tracked,
        )

        diag_kpi_default = "mRAdwgV"
        diag_pivot_default = "JQEwDK"
        diag_kpi_ids = [
            value.strip()
            for value in str(os.getenv("DIAG_SELECTION_KPI_IDS", diag_kpi_default)).split(",")
            if value.strip()
        ]
        diag_pivot_ids = [
            value.strip()
            for value in str(os.getenv("DIAG_SELECTION_PIVOT_IDS", diag_pivot_default)).split(",")
            if value.strip()
        ]

        for object_id in diag_kpi_ids:
            try:
                value = self.get_kpi_value(object_id)
                logger.info(
                    "Selection diagnostic KPI state=%s field=%s object_id=%s qText=%s qNum=%s",
                    state_name,
                    field,
                    object_id,
                    value.get("qText"),
                    value.get("qNum"),
                )
            except Exception as exc:
                logger.warning(
                    "Falha no diagnostico KPI apos filtro state=%s field=%s object_id=%s: %s",
                    state_name,
                    field,
                    object_id,
                    exc,
                )

        for object_id in diag_pivot_ids:
            try:
                data = self.get_hypercube_data(object_id, max_rows=3, max_cols=20)
                rows = data.get("rows") or []
                logger.info(
                    "Selection diagnostic pivot state=%s field=%s object_id=%s rows=%s first_row=%s",
                    state_name,
                    field,
                    object_id,
                    len(rows),
                    rows[0] if rows else None,
                )
            except Exception as exc:
                logger.warning(
                    "Falha no diagnostico pivot apos filtro state=%s field=%s object_id=%s: %s",
                    state_name,
                    field,
                    object_id,
                    exc,
                )

    def _normalize_selection_value(self, value: Any) -> str:
        return str(value or "").strip().casefold()

    def _numeric_selection_value(self, value: Any) -> Optional[float]:
        if isinstance(value, bool) or value is None:
            return None
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return None
        return numeric if math.isfinite(numeric) else None

    def _selection_value_matches_cell(self, requested: Any, cell: Dict[str, Any]) -> bool:
        text_value = cell.get("qText") if "qText" in cell else cell.get("text")
        numeric_value = cell.get("qNum") if "qNum" in cell else cell.get("num")
        if self._normalize_selection_value(requested) == self._normalize_selection_value(text_value):
            return True
        requested_num = self._numeric_selection_value(requested)
        cell_num = self._numeric_selection_value(numeric_value)
        return requested_num is not None and cell_num is not None and requested_num == cell_num

    def _is_field_active_in_selections(self, selections: List[Dict[str, Any]], field: str) -> bool:
        normalized_field = self._normalize_selection_value(field)
        for item in selections:
            if self._normalize_selection_value(item.get("field")) == normalized_field:
                return True
        return False

    def get_final_selection_state(self, selections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Return exact requested values and their final Qlik selection states."""
        selection_summary = self.get_current_selections()
        final_state: List[Dict[str, Any]] = []

        for selection in selections:
            if not isinstance(selection, dict):
                continue
            field = str(selection.get("field") or "").strip()
            requested_values = selection.get("values") or []
            if not field or not isinstance(requested_values, list):
                continue

            selected_values: List[Dict[str, Any]] = []
            inactive_values: List[Any] = []
            for requested in requested_values:
                lookup = self.get_field_values(field, limit=50, search=str(requested))
                candidates = lookup.get("values") or []
                matched = next(
                    (
                        candidate
                        for candidate in candidates
                        if self._selection_value_matches_cell(requested, candidate)
                    ),
                    None,
                )
                if matched is None and self._numeric_selection_value(requested) is not None:
                    lookup = self.get_field_values(field, limit=1000)
                    matched = next(
                        (
                            candidate
                            for candidate in (lookup.get("values") or [])
                            if self._selection_value_matches_cell(requested, candidate)
                        ),
                        None,
                    )

                if matched and matched.get("state") in SELECTED_FIELD_STATES:
                    selected_values.append(
                        {
                            "requested": requested,
                            "text": matched.get("text"),
                            "num": matched.get("num"),
                            "state": matched.get("state"),
                        }
                    )
                else:
                    inactive_values.append(requested)

            summary = next(
                (
                    item
                    for item in selection_summary
                    if self._normalize_selection_value(item.get("field")) == self._normalize_selection_value(field)
                ),
                None,
            )
            final_state.append(
                {
                    "field": field,
                    "requested_values": requested_values,
                    "selected_values": selected_values,
                    "inactive_values": inactive_values,
                    "active": bool(requested_values) and not inactive_values,
                    "selection_summary": summary,
                }
            )

        return final_state

    def _diagnose_selection_via_field_handle(
        self,
        *,
        field: str,
        values: List[Any],
        state_name: str,
        original_error: Exception,
    ) -> None:
        """
        Legacy fallback for diagnostics only.
        Must not be used as the primary filter path.
        """
        try:
            field_res = self._send_request(
                "GetField",
                {"qFieldName": field, "qStateName": state_name},
                handle=self._require_doc_handle(),
            )
            field_handle = field_res.get("qReturn", {}).get("qHandle")
            if field_handle is None:
                logger.error(
                    "Selection fallback diagnostics failed state=%s field=%s reason=%s primary_error=%s",
                    state_name,
                    field,
                    "field_handle_missing",
                    original_error,
                )
                return

            q_field_values = [{"qText": str(v)} for v in values]
            result = self._send_request(
                "SelectValues",
                {"qFieldValues": q_field_values, "qToggleMode": False, "qSoftLock": False},
                handle=field_handle,
            )
            logger.error(
                "Selection fallback diagnostics executed state=%s field=%s values=%s result=%s primary_error=%s",
                state_name,
                field,
                values,
                result,
                original_error,
            )
        except Exception as fallback_exc:
            logger.error(
                "Selection fallback diagnostics failed state=%s field=%s primary_error=%s fallback_error=%s",
                state_name,
                field,
                original_error,
                fallback_exc,
            )

    def _apply_selection_via_list_object(
        self,
        *,
        field: str,
        values: List[Any],
        state_name: str,
    ) -> Dict[str, Any]:
        session_object_id: Optional[str] = None
        try:
            create_payload = {
                "qProp": {
                    "qInfo": {"qType": "filter-list"},
                    "qListObjectDef": {
                        "qStateName": state_name,
                        "qDef": {"qFieldDefs": [field]},
                        "qInitialDataFetch": [{"qTop": 0, "qLeft": 0, "qHeight": 1, "qWidth": 1}],
                    },
                }
            }
            try:
                created = self._send_request(
                    "CreateSessionObject",
                    create_payload,
                    handle=self._require_doc_handle(),
                )
            except Exception as exc:
                logger.error(
                    "CreateSessionObject failed for list object field=%s state=%s payload=%s error=%s",
                    field,
                    state_name,
                    json.dumps(create_payload, ensure_ascii=False),
                    exc,
                )
                raise
            list_handle = (created.get("qReturn") or {}).get("qHandle")
            if list_handle is None:
                raise RuntimeError("Engine did not return a handle for qListObjectDef")

            layout = self._send_request("GetLayout", {}, handle=list_handle).get("qLayout", {})
            session_object_id = (layout.get("qInfo") or {}).get("qId")
            list_object = layout.get("qListObject") or {}
            cells, _total, _scanned, _truncated = self._get_list_object_cells(
                list_handle,
                list_object=list_object,
            )

            matched_elem_numbers: List[int] = []
            matched_values: List[Dict[str, Any]] = []
            missing_values: List[Any] = []
            for requested in values:
                matched = next(
                    (
                        cell
                        for cell in cells
                        if isinstance(cell.get("qElemNumber"), int)
                        and self._selection_value_matches_cell(requested, cell)
                    ),
                    None,
                )
                if matched is None:
                    missing_values.append(requested)
                    continue
                elem_number = matched["qElemNumber"]
                if elem_number not in matched_elem_numbers:
                    matched_elem_numbers.append(elem_number)
                matched_values.append(
                    {
                        "requested": requested,
                        "text": matched.get("qText"),
                        "num": matched.get("qNum"),
                        "elem_number": elem_number,
                    }
                )

            if missing_values:
                sample_values = [
                    {
                        "qText": cell.get("qText"),
                        "qNum": cell.get("qNum"),
                        "qState": cell.get("qState"),
                        "qElemNumber": cell.get("qElemNumber"),
                    }
                    for cell in cells
                ][:20]
                raise QlikSelectionError(
                    f"Valor não encontrado em {field}: {missing_values}. Valores disponíveis (amostra): {sample_values}"
                )

            result = self._send_request(
                "SelectListObjectValues",
                {
                    "qPath": "/qListObjectDef",
                    "qValues": matched_elem_numbers,
                    "qToggleMode": False,
                    "qSoftLock": False,
                },
                handle=list_handle,
            )
            if result.get("qSuccess") is False:
                raise QlikSelectionError(f"O Qlik recusou a seleção do campo {field}: {values}")
            return {"result": result, "matched_values": matched_values}
        finally:
            self._destroy_session_object_if_possible(session_object_id)

    def apply_selections(
        self,
        selections: List[Dict[str, Any]],
        *,
        clear_first: bool = False,
        state_name: str = "$",
        validate_activation: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Applies selections in the current app.
        selections: [{"field": "Instancia", "values": ["1G"]}, ...]
        """
        if not selections:
            return []

        if clear_first:
            self.clear_all()

        self._require_doc_handle()

        applied_selections: List[Dict[str, Any]] = []
        for sel in selections:
            if not isinstance(sel, dict):
                raise QlikSelectionError("Configuração de filtro inválida: cada seleção deve ser um objeto JSON.")

            field = sel.get("field")
            values = sel.get("values", [])

            if not field or not isinstance(values, list) or not values:
                raise QlikSelectionError(
                    f"Configuração de filtro inválida para o campo {field or '(sem nome)'}. Informe uma lista de valores."
                )

            logger.info("Applying filter state=%s field=%s values=%s", state_name, field, values)

            try:
                result = self._apply_selection_via_list_object(
                    field=field,
                    values=values,
                    state_name=state_name,
                )

                applied_selections.append({"field": str(field), "values": list(values)})

                logger.info(
                    "Selection applied successfully state=%s field=%s values=%s result=%s",
                    state_name,
                    field,
                    values,
                    result,
                )
            except Exception as exc:
                logger.error(
                    "Selection failed state=%s field=%s values=%s error=%s",
                    state_name,
                    field,
                    values,
                    exc,
                )
                raise QlikSelectionError(
                    f"Não foi possível aplicar o filtro no campo '{field}' com os valores {values}: {exc}"
                ) from exc
            finally:
                self._log_selection_diagnostics_after_filter(field, values, state_name)

        final_state = self.get_final_selection_state(applied_selections)
        if validate_activation:
            inactive = [item for item in final_state if not item.get("active")]
            if inactive:
                details = [
                    {"field": item.get("field"), "inactive_values": item.get("inactive_values")}
                    for item in inactive
                ]
                raise QlikSelectionError(f"Filtro não aplicado no estado final do Qlik: {details}")
        return final_state

    def _expression_has_set_analysis(self, expression: Any) -> bool:
        if expression is None:
            return False
        return bool(SET_ANALYSIS_RE.search(str(expression)))

    def _extract_expression_field_dependencies(
        self,
        expression: Any,
        *,
        available_fields: Optional[List[str]] = None,
    ) -> List[str]:
        expr = str(expression or "")
        if not expr.strip():
            return []

        deps: List[str] = []
        seen: set[str] = set()

        for match in BRACKET_FIELD_RE.findall(expr):
            normalized = str(match).strip()
            if normalized and normalized.lower() not in seen:
                seen.add(normalized.lower())
                deps.append(normalized)

        if available_fields:
            lower_expr = expr.lower()
            for field in available_fields:
                normalized = str(field).strip()
                if not normalized:
                    continue
                if normalized.lower() in seen:
                    continue
                if normalized.lower() in lower_expr:
                    seen.add(normalized.lower())
                    deps.append(normalized)

        return deps

    def _extract_temporal_dependencies(self, dependencies: List[str]) -> List[str]:
        temporal: List[str] = []
        seen: set[str] = set()
        for dep in dependencies:
            if TEMP_FIELD_RE.search(str(dep) or ""):
                key = str(dep).strip().lower()
                if key and key not in seen:
                    seen.add(key)
                    temporal.append(str(dep).strip())
        return temporal

    def _resolve_master_measure_definition(self, library_id: str) -> Dict[str, Any]:
        if not library_id:
            return {}
        try:
            result = self._send_request(
                "GetMeasure",
                {"qId": library_id},
                handle=self._require_doc_handle(),
            )
            handle = (result.get("qReturn") or {}).get("qHandle")
            if handle is None:
                return {}
            layout = self._send_request("GetLayout", {}, handle=handle).get("qLayout", {})
            qmeasure = layout.get("qMeasure") if isinstance(layout.get("qMeasure"), dict) else {}
            qmeta = layout.get("qMetaDef") if isinstance(layout.get("qMetaDef"), dict) else {}
            return {
                "qDef": qmeasure.get("qDef"),
                "qLabel": qmeasure.get("qLabel") or qmeta.get("title"),
                "qLabelExpression": qmeasure.get("qLabelExpression"),
                "source": "master_measure",
                "library_id": library_id,
            }
        except Exception as exc:
            logger.warning("Falha ao resolver master measure library_id=%s: %s", library_id, exc)
            return {}

    def _resolve_master_dimension_definition(self, library_id: str) -> Dict[str, Any]:
        if not library_id:
            return {}
        try:
            result = self._send_request(
                "GetDimension",
                {"qId": library_id},
                handle=self._require_doc_handle(),
            )
            handle = (result.get("qReturn") or {}).get("qHandle")
            if handle is None:
                return {}
            layout = self._send_request("GetLayout", {}, handle=handle).get("qLayout", {})
            qdim = layout.get("qDim") if isinstance(layout.get("qDim"), dict) else {}
            qmeta = layout.get("qMetaDef") if isinstance(layout.get("qMetaDef"), dict) else {}
            return {
                "qFieldDefs": qdim.get("qFieldDefs") or [],
                "qFieldLabels": qdim.get("qFieldLabels") or [],
                "qLabelExpression": qdim.get("qLabelExpression"),
                "source": "master_dimension",
                "library_id": library_id,
                "title": qmeta.get("title"),
            }
        except Exception as exc:
            logger.warning("Falha ao resolver master dimension library_id=%s: %s", library_id, exc)
            return {}

    def log_object_selection_diagnostics(
        self,
        object_id: str,
        *,
        expected_filter_fields: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Loga diagnóstico de estado/expressões para auditar divergências entre Engine e UI.
        """
        props = self._get_object_properties(object_id)
        layout = self.get_object_layout(object_id)
        qinfo = (layout.get("qInfo") or {})
        qmeta = (props.get("qMetaDef") or {})
        hdef = (props.get("qHyperCubeDef") or {})

        object_type = self._extract_object_type(layout, props) or "-"
        state_name = str(hdef.get("qStateName") or "$")
        dimensions = [item for item in (hdef.get("qDimensions") or []) if isinstance(item, dict)]
        measures = [item for item in (hdef.get("qMeasures") or []) if isinstance(item, dict)]
        available_fields: List[str] = []
        try:
            available_fields = self.get_available_field_names()
        except Exception:
            available_fields = []

        logger.info(
            "Diagnostico objeto object_id=%s qInfo.qId=%s qInfo.qType=%s object_type=%s qStateName=%s title=%s",
            object_id,
            qinfo.get("qId"),
            qinfo.get("qType"),
            object_type,
            state_name,
            qmeta.get("title") or (layout.get("qMeta") or {}).get("title") or layout.get("title"),
        )

        has_set_analysis = False
        all_dependencies: List[str] = []
        all_dependencies_seen: set[str] = set()
        for index, dim in enumerate(dimensions):
            qdef = dim.get("qDef") if isinstance(dim.get("qDef"), dict) else {}
            library_id = str(dim.get("qLibraryId") or "").strip()
            field_defs = qdef.get("qFieldDefs") or []
            label_expr = qdef.get("qLabelExpression")
            source = "inline_dimension"
            if (not field_defs) and library_id:
                resolved_dim = self._resolve_master_dimension_definition(library_id)
                resolved_defs = resolved_dim.get("qFieldDefs")
                if isinstance(resolved_defs, list) and resolved_defs:
                    field_defs = resolved_defs
                if not label_expr:
                    label_expr = resolved_dim.get("qLabelExpression")
                source = resolved_dim.get("source") or source

            field_expr = " | ".join(str(value) for value in field_defs if value is not None)
            dim_has_set = self._expression_has_set_analysis(field_expr) or self._expression_has_set_analysis(label_expr)
            has_set_analysis = has_set_analysis or dim_has_set
            deps = self._extract_expression_field_dependencies(field_expr, available_fields=available_fields)
            temporal_deps = self._extract_temporal_dependencies(deps)
            for dep in deps:
                key = dep.strip().lower()
                if key and key not in all_dependencies_seen:
                    all_dependencies_seen.add(key)
                    all_dependencies.append(dep)
            logger.info(
                "Diagnostico dimensao object_id=%s index=%s source=%s library_id=%s field_defs=%s label_expression=%s set_analysis=%s dependencies=%s temporal_dependencies=%s",
                object_id,
                index,
                source,
                library_id or None,
                field_defs,
                label_expr,
                dim_has_set,
                deps,
                temporal_deps,
            )

        for index, measure in enumerate(measures):
            qdef = measure.get("qDef") if isinstance(measure.get("qDef"), dict) else {}
            expr = qdef.get("qDef")
            label = qdef.get("qLabel")
            label_expr = qdef.get("qLabelExpression")
            library_id = str(measure.get("qLibraryId") or "").strip()
            source = "inline_measure"
            if (not expr) and library_id:
                resolved_measure = self._resolve_master_measure_definition(library_id)
                expr = expr or resolved_measure.get("qDef")
                label = label or resolved_measure.get("qLabel")
                label_expr = label_expr or resolved_measure.get("qLabelExpression")
                source = resolved_measure.get("source") or source
            mea_has_set = self._expression_has_set_analysis(expr) or self._expression_has_set_analysis(label_expr)
            has_set_analysis = has_set_analysis or mea_has_set
            deps = self._extract_expression_field_dependencies(expr, available_fields=available_fields)
            temporal_deps = self._extract_temporal_dependencies(deps)
            for dep in deps:
                key = dep.strip().lower()
                if key and key not in all_dependencies_seen:
                    all_dependencies_seen.add(key)
                    all_dependencies.append(dep)
            logger.info(
                "Diagnostico medida object_id=%s index=%s source=%s library_id=%s label=%s expression=%s label_expression=%s set_analysis=%s dependencies=%s temporal_dependencies=%s",
                object_id,
                index,
                source,
                library_id or None,
                label,
                expr,
                label_expr,
                mea_has_set,
                deps,
                temporal_deps,
            )

        if state_name != "$":
            logger.warning(
                "Objeto em estado alternativo object_id=%s qStateName=%s observacao=%s",
                object_id,
                state_name,
                "selecoes atuais estao sendo aplicadas no estado $ por padrao",
            )

        if has_set_analysis:
            logger.warning(
                "Set analysis detectado no objeto object_id=%s observacao=%s",
                object_id,
                "a expressao pode ignorar selecoes globais",
            )

        normalized_expected = [str(value).strip() for value in (expected_filter_fields or []) if str(value).strip()]
        missing_expected: List[str] = []
        if normalized_expected:
            all_deps_lower = {value.lower() for value in all_dependencies}
            for field in normalized_expected:
                if field.lower() not in all_deps_lower:
                    missing_expected.append(field)
            logger.info(
                "Diagnostico filtros x dependencias object_id=%s expected_filters=%s expression_dependencies=%s missing_expected_filters=%s",
                object_id,
                normalized_expected,
                all_dependencies,
                missing_expected,
            )

        return {
            "object_id": object_id,
            "qInfo_qId": qinfo.get("qId"),
            "qInfo_qType": qinfo.get("qType"),
            "object_type": object_type,
            "qStateName": state_name,
            "title": qmeta.get("title") or (layout.get("qMeta") or {}).get("title") or layout.get("title"),
            "has_set_analysis": has_set_analysis,
            "expression_dependencies": all_dependencies,
            "missing_expected_filters": missing_expected,
            "dimensions": len(dimensions),
            "measures": len(measures),
        }

    # ------------------------------------------------------------------
    # Públicos
    # ------------------------------------------------------------------
    def list_kpi_objects(self, app_id: str) -> List[Dict[str, Any]]:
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
        elif isinstance(result, list):
            items = result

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
            except Exception as exc:
                logger.debug("Falha ao obter propriedades de %s: %s", obj_id, exc)

            value: Optional[Dict[str, Any]] = None
            if obj_id and obj_type in {"kpi", "masterobject"}:
                try:
                    value = self.get_kpi_value(obj_id)
                except Exception as exc:
                    logger.debug("Falha ao obter valor de KPI %s: %s", obj_id, exc)

            objects.append(
                {"id": obj_id, "type": obj_type, "title": title, "definition": definition, "value": value}
            )
        return objects

    def open_doc(self, app_id: str) -> None:
        if self._closed:
            raise RuntimeError("Cliente já foi fechado.")

        if self._current_app == app_id and self._doc_handle is not None:
            return

        try:
            result = self._send_request("OpenDoc", {"qDocName": app_id}, handle=-1)
        except RuntimeError as exc:
            if "1002" in str(exc):
                logger.info("App já aberto; tentando obter handle ativo", extra={"app_id": app_id})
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
        result = self._send_request(
            "EvaluateEx",
            {"qExpression": expression_id},
            handle=self._require_doc_handle(),
        )
        return result.get("qValue", {})

    def get_kpi_value(self, object_id: str) -> Dict[str, Any]:
        handle = self._get_object_handle(object_id)
        layout = self.get_object_layout(object_id)

        hypercube = layout.get("qHyperCube") or {}
        value = {"id": object_id, "qText": None, "qNum": None}
        source = "none"

        totals = hypercube.get("qGrandTotalRow") or []
        if totals:
            cell = totals[0]
            value["qText"] = cell.get("qText")
            value["qNum"] = cell.get("qNum")
            source = "qGrandTotalRow"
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
                source = "GetHyperCubeData.qMatrix"

        if value["qText"] is None and hypercube.get("qDataPages"):
            matrix = hypercube["qDataPages"][0].get("qMatrix") or []
            extracted = self._extract_value_from_matrix(matrix)
            value["qText"] = extracted.get("qText")
            value["qNum"] = extracted.get("qNum")
            source = "layout.qDataPages.qMatrix"

        logger.info(
            "KPI extraido object_id=%s source=%s qText=%s qNum=%s",
            object_id,
            source,
            value.get("qText"),
            value.get("qNum"),
        )

        return value

    def get_object_properties(self, object_id: str) -> Dict[str, Any]:
        return self._get_object_properties(object_id)

    def get_object_type(self, object_id: str) -> Optional[str]:
        props = self._get_object_properties(object_id)
        layout = self.get_object_layout(object_id)
        return self._extract_object_type(layout, props)

    def get_object_layout(self, object_id: str) -> Dict[str, Any]:
        handle = self._get_object_handle(object_id)
        result = self._send_request("GetLayout", {}, handle=handle)
        return result.get("qLayout", {})

    def get_hypercube_data(
        self,
        object_id: str,
        *,
        max_rows: int = 200,
        max_cols: int = 50,
    ) -> Dict[str, Any]:
        handle = self._get_object_handle(object_id)
        props = self._get_object_properties(object_id)
        layout = self.get_object_layout(object_id)

        hypercube = layout.get("qHyperCube") or {}
        dimension_defs = self._extract_dimension_definitions(props)
        measure_defs = self._extract_measure_definitions(props)
        dimensions_info = hypercube.get("qDimensionInfo") or []
        measures_info = hypercube.get("qMeasureInfo") or []

        dimension_count = max(len(dimensions_info), len(dimension_defs))
        measure_count = max(len(measures_info), len(measure_defs))

        dimensions = [
            self._serialize_dimension_info(
                dimensions_info[index] if index < len(dimensions_info) and isinstance(dimensions_info[index], dict) else {},
                dimension_defs[index] if index < len(dimension_defs) else {},
                index,
            )
            for index in range(dimension_count)
        ]

        measures = [
            self._serialize_measure_info(
                measures_info[index] if index < len(measures_info) and isinstance(measures_info[index], dict) else {},
                measure_defs[index] if index < len(measure_defs) else {},
                index,
            )
            for index in range(measure_count)
        ]

        size = hypercube.get("qSize") or {}
        default_width = len(dimensions) + len(measures) or 1
        width = max(1, min(int(size.get("qcx") or default_width), max_cols))
        height = max(1, min(int(size.get("qcy") or 1), max_rows))
        raw_object_type = self._extract_object_type(layout, props) or ""
        object_type = raw_object_type.lower()
        q_mode = str(hypercube.get("qMode") or "").upper()
        has_layout_pivot_pages = bool(hypercube.get("qPivotDataPages"))
        is_pivot = (
            "pivot" in object_type
            or q_mode == "P"
            or has_layout_pivot_pages
        )
        data_source = "qDataPages"

        pivot_pages: List[Dict[str, Any]] = []
        data_pages: List[Dict[str, Any]] = []
        if is_pivot:
            layout_pivot_pages = hypercube.get("qPivotDataPages") or []
            if layout_pivot_pages:
                pivot_pages = [page for page in layout_pivot_pages if isinstance(page, dict)]
                data_source = "layout.qPivotDataPages"
            if not pivot_pages:
                pivot_pages = self._get_hypercube_pivot_data(handle, width=width, height=height)
                data_source = "GetHyperCubePivotData"
            logger.info(
                "Hypercube object_id=%s object_type=%s q_mode=%s is_pivot=%s usando_fonte=%s pivot_pages=%s",
                object_id,
                raw_object_type or "-",
                q_mode or "-",
                is_pivot,
                data_source,
                len(pivot_pages),
            )
        else:
            layout_pages = hypercube.get("qDataPages") or []
            if layout_pages:
                data_pages = [page for page in layout_pages if isinstance(page, dict)]
                data_source = "layout.qDataPages"
            if not data_pages:
                data_pages = self._get_hypercube_data(handle, width=width, height=height)
                data_source = "GetHyperCubeData"
            logger.info(
                "Hypercube object_id=%s object_type=%s q_mode=%s is_pivot=%s usando_fonte=%s data_pages=%s",
                object_id,
                raw_object_type or "-",
                q_mode or "-",
                is_pivot,
                data_source,
                len(data_pages),
            )

        matrix: List[List[Dict[str, Any]]] = []
        if not is_pivot:
            for page in data_pages:
                page_matrix = page.get("qMatrix") or []
                matrix.extend([row for row in page_matrix if isinstance(row, list)])

        columns = [
            {"kind": "dimension", **dimension}
            for dimension in dimensions
        ] + [
            {"kind": "measure", **measure}
            for measure in measures
        ]

        title = (
            self._extract_title_from_properties(props)
            or (layout.get("qMeta") or {}).get("title")
            or layout.get("title")
        )

        row_header_title = dimensions[0]["title"] if dimensions else "Linha"
        pivot_preview = {"column_headers": [], "row_headers": [], "rows": []}
        rows_output = self._serialize_matrix_rows(matrix, columns)
        if is_pivot:
            pivot_preview = self._extract_pivot_table_rows(pivot_pages, row_header_title=row_header_title)
            rows_output = pivot_preview.get("rows") or []
            logger.info(
                "Pivot extraido object_id=%s row_header=%s row_headers=%s column_headers=%s preview_rows=%s",
                object_id,
                row_header_title,
                (pivot_preview.get("row_headers") or [])[:10],
                (pivot_preview.get("column_headers") or [])[:20],
                (rows_output or [])[:3],
            )

        return {
            "id": object_id,
            "type": "hypercube",
            "object_type": raw_object_type or object_type,
            "title": title,
            "dimensions": dimensions,
            "measures": measures,
            "q_size": {"qcx": size.get("qcx"), "qcy": size.get("qcy")},
            "data_pages": data_pages,
            "pivot_data_pages": pivot_pages,
            "data_source": data_source,
            "is_pivot": is_pivot,
            "data_matrix": [
                [self._serialize_matrix_cell(cell) for cell in row]
                for row in matrix
            ],
            "pivot_preview": pivot_preview,
            "rows": rows_output,
        }

    def get_kpi_info(self, object_id: str) -> Dict[str, Any]:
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
        result = self._send_request("GetDocList", {}, handle=-1)
        apps = result.get("qDocList", []) or []
        return pd.DataFrame(apps)

    def get_layout(self) -> Dict[str, Any]:
        result = self._send_request("GetAppLayout", {}, handle=self._require_doc_handle())
        return result.get("qLayout", {})

    def close(self) -> None:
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
