from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from configs.settings import PermissionLevel, Settings, load_settings
from utils.database import create_all, get_session, init_engine
from utils.repo import Repo

from qlik.engine_client import QlikEngineClient
from qlik.notification_service import NotificationService, WebhookNotificationService
from qlik.payload_builder import build_webhook_payload
from qlik.qlik_client import (
    CheckResult,
    calculate_sha256,
    check_one_qvf,
    compute_diff,
    extract_qvf_snapshot,
)
from qlik.semantic_diff import compute_semantic_diff
from qlik.semantic_snapshot import capture_semantic_snapshot


OK_LEVEL = logging.INFO + 5


class MaskSecretsFilter(logging.Filter):
    """Filtro para ocultar valores sensíveis dos registos de log."""

    def __init__(self, secrets_list: List[Optional[str]]) -> None:
        super().__init__()
        self.secrets = [s for s in secrets_list if s]

    def _mask(self, value: str) -> str:
        masked = value
        for secret in self.secrets:
            if secret:
                masked = masked.replace(secret, "***")
        return masked

    def filter(self, record: logging.LogRecord) -> bool:
        if not self.secrets:
            return True
        if isinstance(record.msg, str):
            record.msg = self._mask(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(
                self._mask(arg) if isinstance(arg, str) else arg
                for arg in record.args
            )
        for key, value in list(record.__dict__.items()):
            if isinstance(value, str):
                record.__dict__[key] = self._mask(value)
        return True


class JsonFormatter(logging.Formatter):
    """Formatador JSON para logs estruturados."""

    def __init__(self) -> None:
        super().__init__(datefmt="%Y-%m-%d %H:%M:%S,%f")

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(
                record.created, tz=timezone.utc
            ).isoformat(sep="T", timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        # campos extras úteis
        for field in ("panel_id", "file_name", "hash_prefix", "status_code", "webhook_response"):
            value = getattr(record, field, None)
            if value:
                payload[field] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class PlainFormatter(logging.Formatter):
    """Formatador de texto simples com campos contextuais."""

    template = (
        "%(asctime)s %(levelname)-8s %(name)-15s "
        "%(message)s [%(panel_id)s %(file_name)s %(hash_prefix)s]"
    )

    def __init__(self) -> None:
        super().__init__(self.template, datefmt="%Y-%m-%d %H:%M:%S")

    def format(self, record: logging.LogRecord) -> str:
        for field in ("panel_id", "file_name", "hash_prefix"):
            if not hasattr(record, field):
                setattr(record, field, "-")
        return super().format(record)


def _to_log_level(name: str) -> int:
    """Converte o nome do nível de log para o valor inteiro correspondente."""
    mapping = {
        "CRITICAL": 50,
        "ERROR": 40,
        "WARNING": 30,
        "INFO": 20,
        "DEBUG": 10,
        "TRACE": 5,
    }
    return mapping.get(name.upper(), logging.INFO)


def configure_logging(settings: Settings) -> None:
    """Configura o logging estruturado para o serviço."""
    log_level = _to_log_level(settings.log_level)
    handler = logging.StreamHandler()

    if settings.log_format == "json":
        formatter = JsonFormatter()
    else:
        formatter = PlainFormatter()

    handler.setFormatter(formatter)

    # mascarar segredos
    secrets_to_mask = [settings.scanner_token or ""]
    handler.addFilter(MaskSecretsFilter(secrets_to_mask))

    # em formato texto, garante campos contextuais
    if settings.log_format != "json":

        class ContextFilter(logging.Filter):
            def filter(self, record):
                for field in ("panel_id", "file_name", "hash_prefix"):
                    if not hasattr(record, field):
                        setattr(record, field, "-")
                return True

        handler.addFilter(ContextFilter())

    root = logging.getLogger()
    root.setLevel(log_level)
    # limpa handlers antigos
    for h in root.handlers[:]:
        root.removeHandler(h)
    root.addHandler(handler)

    logging.addLevelName(OK_LEVEL, "OK")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)


logger = logging.getLogger("qlik.scanner")


def _log_ok(message: str, *args: Any, **kwargs: Any) -> None:
    if logger.isEnabledFor(OK_LEVEL):
        logger.log(OK_LEVEL, message, *args, **kwargs)


def _list_qvf_files(directory: Path) -> List[Path]:
    """Lista ficheiros candidatos (nao .lock e nao diretórios)."""
    try:
        all_files = directory.glob("*")
        qvf_files = [
            f
            for f in all_files
            if f.is_file() and not f.name.lower().endswith(".lock")
        ]
        logger.debug(
            "Encontrados %d ficheiros candidatos em %s", len(qvf_files), directory
        )
        return sorted(qvf_files)
    except OSError as e:
        logger.error("Não foi possível listar ficheiros em %s: %s", directory, e)
        return []


def _get_authorized_contacts(
    session_factory: Callable[[], Session],
    panel_id: int,
    min_level: PermissionLevel,
) -> List[Dict[str, Optional[str]]]:
    """Busca os contactos autorizados (telefone e/ou e-mail) para um painel."""
    session = session_factory()
    try:
        repo = Repo(session)
        return repo.get_authorized_contacts(panel_id, min_level)
    finally:
        session.close()


def _resolve_min_permission_for_panel(
    panel_id: int,
    session_factory: Callable[[], Session],
    default_min: PermissionLevel,
) -> PermissionLevel:
    """Obtém o nível mínimo configurado no painel, com fallback global."""
    session = session_factory()
    try:
        repo = Repo(session)
        panel = repo.get_panel_by_id(panel_id)
        return PermissionLevel.from_string(
            getattr(panel, "min_permission_level", None),
            default=default_min,
        )
    except Exception:
        return default_min
    finally:
        session.close()

def _log_diff_details(result: CheckResult) -> None:
    """Regista os detalhes de um diff (adicionado, removido, alterado)."""
    diff = result.diff
    ctx = {
        "panel_id": result.panel_id,
        "file_name": result.file_name,
        "hash_prefix": result.sha256[:7],
    }
    added = diff.get("added", []) or []
    removed = diff.get("removed", []) or []
    changed = diff.get("changed", []) or []

    if not any([added, removed, changed]):
        logger.info("Diff vazio", extra=ctx)
        return

    for e in added:
        logger.info(
            "Ficheiro ADD: %s (sz=%s)",
            e.get("filename"),
            e.get("file_size"),
            extra=ctx,
        )
    for e in removed:
        logger.info("Ficheiro DEL: %s", e.get("filename"), extra=ctx)
    for e in changed:
        b = e.get("before", {}) or {}
        a = e.get("after", {}) or {}
        logger.info(
            "Ficheiro CHG: %s (sz %s->%s)",
            e.get("filename"),
            b.get("file_size"),
            a.get("file_size"),
            extra=ctx,
        )


def _build_payload(
    result: CheckResult,
    authorized_contacts: Iterable[Dict[str, Optional[str]]],
    semantic_snapshot: Optional[Dict[str, Any]] = None,
    semantic_diff: Optional[List[str]] = None,
    notification_channel: Optional[str] = None,
    rule_object_id: Optional[str] = None,
    notification_rule_id: Optional[int] = None,
    reference_period: Optional[str] = None,
    trigger_type: Optional[str] = None,
    filter_config: Optional[Dict[str, Any]] = None,
    resolved_filter_config: Optional[Dict[str, Any]] = None,
    applied_selections: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Wrapper para manter compatibilidade com scheduler/tests."""
    return build_webhook_payload(
        result,
        authorized_contacts,
        semantic_snapshot=semantic_snapshot,
        semantic_diff=semantic_diff,
        notification_channel=notification_channel,
        rule_object_id=rule_object_id,
        notification_rule_id=notification_rule_id,
        reference_period=reference_period,
        trigger_type=trigger_type,
        filter_config=filter_config,
        resolved_filter_config=resolved_filter_config,
        applied_selections=applied_selections,
    )


def _process_result(
    result: CheckResult,
    settings: Settings,
    session_factory: Callable[[], Session],
    engine_client: Optional[QlikEngineClient],
    notification_service: NotificationService,
) -> None:
    """Processa um CheckResult: regista o diff, busca contactos e notifica."""
    context = {
        "panel_id": result.panel_id,
        "file_name": result.file_name,
        "hash_prefix": result.sha256[:7],
    }

    if result.first_run:
        logger.info("Primeira captura registada", extra=context)
        return

    if result.skip_notification:
        logger.info("Sem diferenças relevantes", extra=context)
        return

    _log_diff_details(result)

    min_level = _resolve_min_permission_for_panel(
        result.panel_id, session_factory, settings.default_min_permission
    )
    authorized_contacts = _get_authorized_contacts(
        session_factory, result.panel_id, min_level
    )
    logger.info(
        "Encontrados %d contactos autorizados", len(authorized_contacts), extra=context
    )
    if not authorized_contacts:
        logger.warning(
            "Nenhum contacto autorizado (>= %s), notificação ignorada",
            min_level.value,
            extra=context,
        )
        return

    semantic_snapshot: Optional[Dict[str, Any]] = None
    semantic_diff: Optional[List[str]] = None

    if engine_client:
        sem_session = session_factory()
        try:
            repo = Repo(sem_session)
            previous_semantic = repo.get_semantic_snapshot(result.panel_id)
            semantic_snapshot = capture_semantic_snapshot(result.panel_id, engine_client)
            if semantic_snapshot:
                semantic_diff = compute_semantic_diff(
                    previous_semantic, semantic_snapshot
                )
                repo.upsert_semantic_snapshot(result.panel_id, semantic_snapshot)
                sem_session.commit()
        except Exception as exc:
            sem_session.rollback()
            logger.error(
                "Falha ao capturar snapshot semântico: %s", exc, extra=context
            )
            return
        finally:
            sem_session.close()

    payload = _build_payload(
        result, authorized_contacts, semantic_snapshot, semantic_diff
    )
    notification_service.send_on_change(
        {
            "id": result.panel_id,
            "name": result.panel_name,
            "file_name": result.file_name,
            "hash": result.sha256,
        },
        result.diff,
        payload=payload,
        context=context,
    )


def run_all(
    settings: Settings,
    target_files: Optional[Iterable[Path]] = None,
    engine_client: Optional[QlikEngineClient] = None,
    notification_service: Optional[NotificationService] = None,
) -> None:
    """Executa a varredura completa em todos os arquivos QVF."""
    try:
        session_factory: Callable[[], Session] = get_session
        # testa conexão
        with session_factory() as s:
            s.execute(select(1))
    except Exception as e:
        logger.critical(
            "Erro FATAL ao conectar à base de dados: %s. Encerrando varredura.",
            e,
            exc_info=True,
        )
        return

    qvf_dir = settings.resolve_qvf_dir()
    if not qvf_dir.is_dir():
        logger.error("Diretório QVF nao encontrado: %s. Encerrando varredura.", qvf_dir)
        return

    logger.info(
        "Varredura iniciada em: %s",
        qvf_dir,
        extra={"panel_id": "-", "file_name": str(qvf_dir), "hash_prefix": "-"},
    )

    files: List[Path] = (
        [Path(f) for f in target_files] if target_files else _list_qvf_files(qvf_dir)
    )
    if not files:
        logger.info(
            "Nenhum ficheiro candidato encontrado em %s",
            qvf_dir,
            extra={"panel_id": "-", "file_name": str(qvf_dir), "hash_prefix": "-"},
        )
        return

    processed_count = 0
    changed_count = 0

    service = notification_service or WebhookNotificationService(settings)

    for path in files:
        context = {
            "panel_id": "-",
            "file_name": path.name,
            "hash_prefix": "-",
        }
        logger.info("Processando ficheiro: %s", path.name, extra=context)
        try:
            result = check_one_qvf(str(path), session_factory=session_factory)
            processed_count += 1
        except FileNotFoundError:
            logger.warning(
                "Ficheiro nao encontrado durante processamento: %s",
                path.name,
                extra=context,
            )
            continue
        except Exception as exc:  # pragma: no cover - erro inesperado
            logger.error(
                "Falha ao processar ficheiro: %s: %s",
                path.name,
                exc,
                extra=context,
                exc_info=True,
            )
            continue

        if result is None:
            logger.info(
                "Nenhuma alteração detetada para %s", path.name, extra=context
            )
            continue

        changed_count += 1
        _process_result(result, settings, session_factory, engine_client, service)

    logger.info(
        "Varredura concluída. Processados: %d, Alterados: %d",
        processed_count,
        changed_count,
        extra={"panel_id": "-", "file_name": str(qvf_dir), "hash_prefix": "-"},
    )


def _bootstrap_settings() -> Settings:
    """Carrega configuracoes atualizadas e prepara a base de dados."""
    load_settings.cache_clear()
    settings = load_settings()
    configure_logging(settings)
    init_engine(settings.database_url)
    if settings.environment.lower() != "prod":
        create_all()
    logger.info(
        "Scanner bootstrapped",
        extra={
            "panel_id": "-",
            "file_name": settings.qvf_dir or "-",
            "hash_prefix": "-",
            "environment": settings.environment,
        },
    )
    return settings


def main(run_once: bool = False, target_files: Optional[List[Path]] = None) -> None:
    """Ponto de entrada principal via linha de comando."""
    try:
        settings = _bootstrap_settings()
        engine_client = QlikEngineClient(settings)
    except Exception as exc:
        logging.basicConfig(
            level=logging.ERROR, format="%(asctime)s %(levelname)s %(message)s"
        )
        logging.critical(
            "Erro FATAL ao carregar configuracoes: %s. Encerrando.", exc, exc_info=True
        )
        raise SystemExit(1)

    print(f"--- Executando Scanner (run once) em {settings.qvf_dir} ---")
    run_all(settings=settings, target_files=target_files, engine_client=engine_client)
    print("--- Scanner (run once) concluido ---")


def create_app() -> FastAPI:
    """Fabrica de aplicacao FastAPI para integrar o scanner em outros servicos."""
    app = FastAPI(title="QVF Scanner Service")

    @app.on_event("startup")
    async def _startup() -> None:
        _bootstrap_settings()

    return app


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Scanner de QVF (Execucao Unica)."
    )
    parser.add_argument(
        "--run-once",
        action="store_true",
        help="Executa a varredura uma vez e sai (comportamento padrao).",
    )
    args = parser.parse_args()

    main(run_once=True)
