from __future__ import annotations

import json
import logging
import ssl
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import pandas as pd
import websocket

from ..configs.settings import Settings

logger = logging.getLogger(__name__)


class QlikEngineClient:
    """
    Cliente WebSocket para interagir com o Qlik Sense Associative Engine (QIX)
    usando autenticação via certificado. Implementa conexão global e por documento.
    """

    settings: Settings
    wire_logging: bool

    _ws: Optional[websocket.WebSocket] = None
    _doc_handle: Optional[int] = None
    _request_id_counter: int = 1

    def __init__(self, settings: Settings, wire_logging: bool = False):
        self.settings = settings
        self.wire_logging = wire_logging

        # 1. VALIDAÇÃO DE PRÉ-REQUISITOS (Certificados)
        self._validate_certificate_paths()

        # 2. Conecta ao Endpoint Global imediatamente (para poder usar GetDocList)
        self._ws = self._connect(app_id=None)

    # --- Métodos Privados de Conexão e Validação ---

    def _validate_certificate_paths(self):
        """Verifica se os arquivos de certificado e chave existem no disco."""
        cert_path = self.settings.qlik_client_cert
        key_path = self.settings.qlik_client_key
        root_path = self.settings.qlik_root_cert

        for name, path in [("Client Cert", cert_path), ("Client Key", key_path)]:
            if not path or not Path(path).is_file():
                raise FileNotFoundError(
                    f"Caminho do certificado obrigatório não encontrado ou vazio: {name} ({path}). "
                    "Verifique QLIK_CLIENT_CERT e QLIK_CLIENT_KEY no .env (use caminhos absolutos)."
                )

        if self.settings.qlik_verify_cert and (not root_path or not Path(root_path).is_file()):
            raise FileNotFoundError(
                f"Verificação de certificado ativa (QLIK_VERIFY_CERT=True), mas "
                f"ROOT CERT não encontrado ou vazio: {root_path}."
            )

    def _build_ssl_context(self) -> Dict[str, Any]:
        """Cria o contexto SSL para a conexão WebSocket."""
        if not self.settings.qlik_host or self.settings.qlik_host == "localhost":
            return {}

        ssl_ctx = ssl.create_default_context(
            ssl.Purpose.SERVER_AUTH,
            cafile=self.settings.qlik_root_cert if self.settings.qlik_verify_cert else None,
        )

        ssl_ctx.load_cert_chain(
            certfile=self.settings.qlik_client_cert,
            keyfile=self.settings.qlik_client_key,
        )

        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_REQUIRED if self.settings.qlik_verify_cert else ssl.CERT_NONE

        return {"context": ssl_ctx}

    def _build_url(self, app_id: Optional[str] = None) -> str:
        """Constrói a URL wss:// para o endpoint Global (app/engine) ou Documento."""
        endpoint = f"app/{app_id}" if app_id else "app/engine"
        protocol = "wss" if self.settings.qlik_port == 4747 else "ws"

        return (
            f"{protocol}://{self.settings.qlik_host}:{self.settings.qlik_port}/"
            f"{endpoint}?xrfkey={self.settings.qlik_xrfkey}"
        )

    def _build_headers(self) -> Dict[str, str]:
        """Constrói o cabeçalho X-Qlik-User para autenticação baseada em certificado."""
        if self.settings.qlik_user_directory and self.settings.qlik_user_id:
            return {
                "X-Qlik-User": (
                    f"UserDirectory={self.settings.qlik_user_directory};"
                    f"UserId={self.settings.qlik_user_id}"
                )
            }
        return {}

    def _connect(self, app_id: Optional[str] = None) -> websocket.WebSocket:
        """Estabelece a conexão WebSocket com o endpoint especificado."""
        url = self._build_url(app_id)
        ssl_opts = self._build_ssl_context()
        headers = self._build_headers()

        logger.info(f"Tentando conectar a: {url}")

        try:
            ws = websocket.create_connection(
                url,
                header=headers,
                sslopt=ssl_opts,
                enable_multithread=True,
                enable_terminate=True,
                skip_utf8_validation=True,
            )
            logger.info("Conexão WebSocket estabelecida.")
            return ws
        except Exception as e:
            logger.error(f"Falha na conexão WebSocket com Qlik Engine: {e}")
            raise ConnectionError(f"Falha ao conectar ao Qlik Engine: {e}") from e

    def _send(self, method: str, handle: int, params: Union[List[Any], Dict[str, Any]]) -> int:
        """Envia uma requisição JSON-RPC e retorna o ID da requisição."""
        req_id = self._request_id_counter
        request: Dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "handle": handle,
            "params": params,
        }

        if self._ws is None:
            raise ConnectionError("O cliente não está conectado ao WebSocket.")

        json_request = json.dumps(request)
        if self.wire_logging:
            logger.debug(f"--> SENT ({req_id}): {json_request}")

        self._ws.send(json_request)
        self._request_id_counter += 1
        return req_id

    def _recv(self, expected_id: int) -> Dict[str, Any]:
        """Recebe e processa a resposta JSON-RPC."""
        if self._ws is None:
            raise ConnectionError("O cliente não está conectado ao WebSocket.")

        while True:
            response_data = self._ws.recv()
            if self.wire_logging:
                logger.debug(f"<-- RECV: {response_data}")

            response = json.loads(response_data)

            # Resposta de RPC (tem id)
            if "id" in response:
                resp_id = response.get("id")

                if "error" in response:
                    raise RuntimeError(
                        f"Erro do Qlik Engine (ID {resp_id}): {response['error']}"
                    )

                if resp_id != expected_id:
                    logger.warning(
                        f"ID da resposta inesperado. Esperado: {expected_id}, Recebido: {resp_id}"
                    )
                    raise RuntimeError(
                        "Falha ao receber a resposta esperada do Qlik Engine."
                    )

                return response

            # Notificações sem id
            if response.get("change") or response.get("method") in ["OnConnected", "OnTrafficControl"]:
                logger.debug(
                    "Mensagem de estado/controle recebida (sem ID). Ignorando e aguardando próxima..."
                )
                continue

            logger.warning(f"Mensagem desconhecida recebida do Qlik Engine: {response}")
            continue

    def rpc(
        self,
        method: str,
        params: Union[List[Any], Dict[str, Any]],
        handle: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Executa uma chamada RPC completa (send + recv).
        Usa o handle do documento se nenhum for especificado.
        """
        target_handle = handle if handle is not None else self._doc_handle

        if target_handle is None:
            target_handle = -1
            if method not in ["GetDocList", "OpenDoc", "EngineVersion"]:
                raise ValueError(
                    "Nenhum handle especificado e nenhum documento aberto. Chame open_doc primeiro."
                )

        req_id = self._send(method, target_handle, params)
        return self._recv(req_id)

    # --- Métodos Públicos ---

    def get_app_list(self) -> pd.DataFrame:
        """Chama GetDocList para retornar a lista de Apps acessíveis."""
        response = self.rpc("GetDocList", params=[], handle=-1)
        doc_list = response.get("result", {}).get("qDocList", [])

        if not doc_list:
            return pd.DataFrame(columns=["qDocId", "qTitle"])

        records = [{"qDocId": doc["qDocId"], "qTitle": doc["qTitle"]} for doc in doc_list]
        return pd.DataFrame(records)

    def open_doc(self, app_id: str):
        """Abre um documento específico e salva o handle interno."""
        if self._doc_handle is not None:
            logger.warning(
                f"Documento já aberto com handle {self._doc_handle}. Fechando antes de abrir novo."
            )
            self.close()
            self._ws = self._connect(app_id=None)  # Reabre conexão global

        response = self.rpc("OpenDoc", params=[app_id], handle=-1)
        q_return = response.get("result", {}).get("qReturn")

        if q_return and "qHandle" in q_return:
            self._doc_handle = q_return["qHandle"]
            logger.info(f"Documento '{app_id}' aberto. Handle: {self._doc_handle}")
        else:
            error_details = response.get("error", {}).get("message", "Desconhecido")
            raise RuntimeError(
                f"Não foi possível abrir o documento com ID: {app_id}. Erro: {error_details}"
            )

    def evaluate_ex(self, expression: str) -> Any:
        """Chama EvaluateEx no handle do documento e retorna o valor da expressão."""
        if self._doc_handle is None:
            raise ConnectionError("Nenhum documento aberto. Chame open_doc primeiro.")

        response = self.rpc(
            method="EvaluateEx",
            params={"qExpression": expression},
            handle=self._doc_handle,
        )

        q_value = response.get("result", {}).get("qValue")
        if q_value is None:
            return None

        if q_value.get("qIsNumeric"):
            return q_value.get("qNumber")
        return q_value.get("qText")

    def get_layout(self) -> Dict[str, Any]:
        """Obtém o layout do app (GetAppLayout)."""
        if self._doc_handle is None:
            raise ConnectionError("Nenhum documento aberto. Chame open_doc primeiro.")

        response = self.rpc("GetAppLayout", params={}, handle=self._doc_handle)
        return response.get("result", {}).get("qLayout", {})

    def get_sheets(self) -> List[Dict[str, Any]]:
        """
        Retorna a lista de sheets do app atual:
        [
          { "id": "sheetId", "title": "Nome da Sheet" },
          ...
        ]
        """
        if self._doc_handle is None:
            raise ConnectionError("Nenhum documento aberto. Chame open_doc primeiro.")

        response = self.rpc(
            method="GetObjects",
            params={
                "qOptions": {
                    "qTypes": ["sheet"],
                    "qIncludeSessionObjects": False,
                    "qData": {"title": "/qMetaDef/title"},
                }
            },
            handle=self._doc_handle,
        )

        q_list = response.get("result", {}).get("qList", {})
        items = q_list.get("qItems", [])

        sheets: List[Dict[str, Any]] = []
        for it in items:
            sheets.append(
                {
                    "id": it.get("qInfo", {}).get("qId"),
                    "title": it.get("qMetaDef", {}).get("title"),
                }
            )
        return sheets

    # ---------- Helpers de objeto (handle / layout / properties) ----------

    def get_object_handle(self, object_id: str) -> int:
        """
        Retorna o handle de um objeto (ex: KPI, gráfico, advanced-kpi) a partir do qId.
        """
        if self._doc_handle is None:
            raise ConnectionError("Nenhum documento aberto. Chame open_doc primeiro.")

        resp_obj = self.rpc(
            method="GetObject",
            params={"qId": object_id},
            handle=self._doc_handle,
        )

        q_return = resp_obj.get("result", {}).get("qReturn", {})
        obj_handle = q_return.get("qHandle")

        if obj_handle is None:
            raise RuntimeError(f"Não foi possível obter handle para o objeto {object_id}")

        return obj_handle

    def get_object_layout(self, object_id: str) -> Dict[str, Any]:
        """
        Retorna o layout de um objeto (KPI, gráfico, tabela, etc.) pelo qId.
        Usa GetObject -> qHandle -> GetLayout.
        """
        obj_handle = self.get_object_handle(object_id)

        resp_layout = self.rpc(
            method="GetLayout",
            params=[],
            handle=obj_handle,
        )
        return resp_layout.get("result", {}).get("qLayout", {})

    def get_object_properties(self, object_id: str) -> Dict[str, Any]:
        """
        Retorna as propriedades (qProp) de um objeto.
        Importante para pegar qHyperCubeDef e, consequentemente, as EXPRESSÕES.
        """
        obj_handle = self.get_object_handle(object_id)

        resp_prop = self.rpc(
            method="GetProperties",
            params={},
            handle=obj_handle,
        )

        return resp_prop.get("result", {}).get("qProp", {})

    # ---------- Helpers de MEASURE (master measures da biblioteca) ----------

    def get_measure_handle(self, measure_id: str) -> int:
        """
        Retorna o handle de uma master measure (qType='measure') a partir do qId.
        """
        if self._doc_handle is None:
            raise ConnectionError("Nenhum documento aberto. Chame open_doc primeiro.")

        resp = self.rpc(
            method="GetMeasure",
            params={"qId": measure_id},
            handle=self._doc_handle,
        )

        q_return = resp.get("result", {}).get("qReturn", {})
        meas_handle = q_return.get("qHandle")

        if meas_handle is None:
            raise RuntimeError(f"Não foi possível obter handle para a measure {measure_id}")

        return meas_handle

    def get_measure_properties(self, measure_id: str) -> Dict[str, Any]:
        """
        Retorna as propriedades (qProp) de uma master measure.
        Normalmente: qProp.qMeasure.qDef.qDef
        """
        meas_handle = self.get_measure_handle(measure_id)

        resp_prop = self.rpc(
            method="GetProperties",
            params={},
            handle=meas_handle,
        )

        return resp_prop.get("result", {}).get("qProp", {})

    def get_measure_expression(self, measure_id: str) -> str:
        """
        Retorna a expressão Qlik de uma master measure (qType='measure').
        """
        props = self.get_measure_properties(measure_id)

        try:
            return props["qMeasure"]["qDef"]["qDef"]
        except Exception as e:
            raise RuntimeError(
                f"Falha ao extrair expressão da measure {measure_id}: {e}"
            )

    def get_measure_label(self, measure_id: str) -> str:
        """
        Retorna o label/título de uma master measure, quando houver.
        """
        props = self.get_measure_properties(measure_id)
        qmeas = props.get("qMeasure", {})
        qdef = qmeas.get("qDef", {})

        if qdef.get("qLabel"):
            return qdef["qLabel"]

        if qmeas.get("qLabel"):
            return qmeas["qLabel"]

        if qmeas.get("qFallbackTitle"):
            return qmeas["qFallbackTitle"]

        return f"Measure {measure_id}"

    # ---------- KPI Helpers ----------

    def extract_kpi_expression(self, object_id: str) -> str:
        """
        Extrai a expressão principal de um KPI a partir das PROPRIEDADES (qProp).

        Estratégia:
        1) Se houver qHyperCubeDef.qMeasures[0].qDef.qDef  -> usa este (medida inline)
        2) Se houver qHyperCubeDef.qMeasures[0].qLibraryId -> busca a master measure
        3) Caso contrário, lança erro explicando que o tipo não é suportado.
        """
        props = self.get_object_properties(object_id)
        qtype = props.get("qInfo", {}).get("qType", "desconhecido")

        hyper_def = props.get("qHyperCubeDef")
        if not hyper_def:
            raise RuntimeError(
                f"Objeto {object_id} (tipo={qtype}) não possui qHyperCubeDef; "
                f"tipos como text-image, alguns masterobject ou extensões custom "
                f"não são suportados por este extrator padrão."
            )

        measures = hyper_def.get("qMeasures") or []
        if not measures:
            raise RuntimeError(
                f"Objeto {object_id} (tipo={qtype}) não possui medidas em qHyperCubeDef."
            )

        measure_def = measures[0]

        # 1) Medida inline
        qdef = measure_def.get("qDef")
        if isinstance(qdef, dict) and qdef.get("qDef"):
            return qdef["qDef"]

        # 2) Medida da biblioteca (master measure referenciada)
        qlib_id = measure_def.get("qLibraryId")
        if qlib_id:
            return self.get_measure_expression(qlib_id)

        # 3) Não sabemos extrair
        raise RuntimeError(
            f"Medida do objeto {object_id} não possui qDef.qDef nem qLibraryId; "
            f"não é possível extrair expressão automaticamente."
        )

    def get_kpi_value(self, object_id: str) -> Any:
        """Retorna o valor de um KPI específico usando o qId do objeto."""
        expression = self.extract_kpi_expression(object_id)
        value = self.evaluate_ex(expression)
        return value

    def get_kpi_title(self, object_id: str) -> str:
        """
        Retorna o título (label) do KPI usando o qId do objeto.

        Ordem:
        1) layout.title.qString
        2) qHyperCubeDef.qMeasures[0].qDef.qLabel
        3) qHyperCubeDef.qMeasures[0].qFallbackTitle
        4) Label da master measure (se usar qLibraryId)
        """
        # 1) Tenta pegar do layout (caso tenha título visual configurado)
        layout = self.get_object_layout(object_id)
        title_data = layout.get("title")
        if isinstance(title_data, dict) and "qString" in title_data:
            return title_data["qString"]

        # 2) Tenta pegar das propriedades (definição da medida)
        props = self.get_object_properties(object_id)
        qtype = props.get("qInfo", {}).get("qType", "desconhecido")

        hyper_def = props.get("qHyperCubeDef")
        if not hyper_def:
            return f"(KPI sem título - tipo={qtype})"

        measures = hyper_def.get("qMeasures") or []
        if not measures:
            return f"(KPI sem título - tipo={qtype})"

        measure_def = measures[0]

        # Medida inline
        qdef = measure_def.get("qDef", {})
        if isinstance(qdef, dict):
            if qdef.get("qLabel"):
                return qdef["qLabel"]

        if measure_def.get("qFallbackTitle"):
            return measure_def["qFallbackTitle"]

        # Medida de biblioteca
        qlib_id = measure_def.get("qLibraryId")
        if qlib_id:
            return self.get_measure_label(qlib_id)

        return "(KPI sem título)"

    def get_kpi_info(self, object_id: str) -> Dict[str, Any]:
        """
        Retorna um dicionário com:
        - id: qId do objeto
        - title: título do KPI
        - expression: expressão Qlik completa
        - value: valor calculado (EvaluateEx)
        """
        title = self.get_kpi_title(object_id)
        expression = self.extract_kpi_expression(object_id)
        value = self.evaluate_ex(expression)

        return {
            "id": object_id,
            "title": title,
            "expression": expression,
            "value": value,
        }

    def close(self):
        """Fecha a conexão WebSocket."""
        if self._ws:
            self._ws.close()
            self._ws = None
            self._doc_handle = None
            logger.info("Conexão Qlik Engine fechada.")
