from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("qlik.engine_client")


def _to_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class QlikEngineSettings:
    """Configuracao basica para falar com a Qlik Engine (stub friendly)."""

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
        """Cria configuracao a partir do objeto Settings do app."""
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
    Cliente leve (stub amigavel) para integrar com o watcher e semantic capture.

    A implementacao real pode ser plugada depois; por agora expomos os metodos
    esperados pelo watcher e pelo modulo semantic_snapshot.
    """

    def __init__(
        self,
        settings: QlikEngineSettings | Any,
        *,
        objects_provider: Optional[Callable[[str], List[Dict[str, Any]]]] = None,
    ):
        if isinstance(settings, QlikEngineSettings):
            self.settings = settings
        else:
            self.settings = QlikEngineSettings.from_settings(settings)

        self._objects_provider = objects_provider
        self._closed = False
        self._current_app: Optional[str] = None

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
        """Factory usada pelo watcher: le variaveis de ambiente e cria o cliente."""
        return cls(QlikEngineSettings.from_env())

    # ------------------------------------------------------------------
    # Metodos usados pelo watcher / semantic snapshot
    # ------------------------------------------------------------------
    def list_kpi_objects(self, app_id: str) -> List[Dict[str, Any]]:
        """
        Retorna objetos da app. Implementacao atual e um stub seguro.
        """
        if self._closed:
            logger.warning("list_kpi_objects chamado com cliente fechado", extra={"app_id": app_id})
            return []

        if self._objects_provider:
            return self._objects_provider(app_id)

        logger.info(
            "list_kpi_objects (stub) chamado",
            extra={"app_id": app_id, "host": self.settings.host, "port": self.settings.port},
        )
        return [
            {
                "id": f"{app_id}::kpi_1",
                "type": "kpi",
                "title": "Stub KPI 1",
                "definition": "Sum(Sales)",
            }
        ]

    def open_doc(self, app_id: str) -> None:
        """Abre app (stub)."""
        if self._closed:
            logger.warning("open_doc chamado com cliente fechado", extra={"app_id": app_id})
            return
        self._current_app = app_id
        logger.info("App marcada como aberta", extra={"app_id": app_id})

    def evaluate_ex(self, expression_id: str) -> Dict[str, Any]:
        """Avalia expressao (stub)."""
        return {"qText": f"expr:{expression_id}", "qNum": None}

    def get_kpi_value(self, object_id: str) -> Dict[str, Any]:
        """Retorna valor simples de KPI (stub)."""
        return {"qText": "0", "qNum": 0, "id": object_id}

    def get_object_layout(self, object_id: str) -> Dict[str, Any]:
        """Retorna layout basico (stub)."""
        return {"qInfo": {"qId": object_id}, "app": self._current_app, "stub": True}

    def close(self) -> None:
        """Libera recursos (noop no stub)."""
        if self._closed:
            return
        self._closed = True
        self._current_app = None
        logger.info("QlikEngineClient fechado")

    def __enter__(self) -> "QlikEngineClient":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
