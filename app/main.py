from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List

import requests
from sqlalchemy.orm import Session, sessionmaker

from .database import Base, create_engine_from_url, create_session_factory
from .qlik_client import CheckResult, check_one_qvf
from .repo import Repo
from .settings import PermissionLevel, Settings, load_settings

OK_LEVEL = logging.INFO + 5


class ExtraAwareFormatter(logging.Formatter):
    """Formatter that injects default values for optional log extras."""

    def format(self, record: logging.LogRecord) -> str:
        if not hasattr(record, "panel_id"):
            record.panel_id = "-"
        if not hasattr(record, "file_name"):
            record.file_name = "-"
        return super().format(record)


def configure_logging() -> None:
    """Configure structured logging for the service with contextual fields."""

    handler = logging.StreamHandler()
    handler.setFormatter(
        ExtraAwareFormatter(
            "%(asctime)s %(levelname)s %(name)s panel_id=%(panel_id)s file=%(file_name)s %(message)s"
        )
    )

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    root.addHandler(handler)

    logging.addLevelName(OK_LEVEL, "OK")


logger = logging.getLogger(__name__)


def _log_ok(message: str, *args, **kwargs) -> None:
    if logger.isEnabledFor(OK_LEVEL):
        logger.log(OK_LEVEL, message, *args, **kwargs)


def _list_qvf_files(directory: Path) -> List[Path]:
    files = sorted(directory.glob("*.qvf"))
    return files


def _get_authorized(
    session_factory: sessionmaker[Session],
    panel_id: int,
    min_level: PermissionLevel,
) -> List[Dict[str, str]]:
    session = session_factory()
    try:
        repo = Repo(session)
        return repo.get_authorized_phones(panel_id, min_level)
    finally:
        session.close()


def _log_diff_details(result: CheckResult) -> None:
    diff = result.diff
    context = {"panel_id": result.panel_id, "file_name": result.file_name}

    added = diff.get("added", [])
    removed = diff.get("removed", [])
    changed = diff.get("changed", [])

    if not added and not removed and not changed:
        logger.info("Diff vazio para o painel", extra=context)
        return

    for entry in added:
        logger.info(
            "Arquivo adicionado: %s (size=%s crc=%s)",
            entry.get("filename"),
            entry.get("file_size"),
            entry.get("crc"),
            extra=context,
        )
    for entry in removed:
        logger.info(
            "Arquivo removido: %s (size=%s crc=%s)",
            entry.get("filename"),
            entry.get("file_size"),
            entry.get("crc"),
            extra=context,
        )
    for entry in changed:
        before = entry.get("before", {})
        after = entry.get("after", {})
        logger.info(
            "Arquivo alterado: %s (size %s -> %s, crc %s -> %s)",
            entry.get("filename"),
            before.get("file_size"),
            after.get("file_size"),
            before.get("crc"),
            after.get("crc"),
            extra=context,
        )


def _build_payload(result: CheckResult, authorized: Iterable[Dict[str, str]]) -> Dict[str, Any]:
    return {
        "panel": {
            "id": result.panel_id,
            "name": result.panel_name,
            "file_name": result.file_name,
        },
        "triggered_at": datetime.now(timezone.utc).isoformat(),
        "sha256": result.sha256,
        "previous_snapshot": result.previous_snapshot,
        "current_snapshot": result.current_snapshot,
        "diff": result.diff,
        "authorized_phones": list(authorized),
        "instrucoes": "Gerar texto breve e executivo com mudanças (de → para) e percentuais.",
    }


def notify_webhook(settings: Settings, payload: Dict[str, Any], context: Dict[str, Any]) -> None:
    headers = {"Content-Type": "application/json"}
    if settings.gemini_api_key:
        headers["Authorization"] = f"Bearer {settings.gemini_api_key}"

    try:
        response = requests.post(
            settings.gemini_webhook_url,
            json=payload,
            headers=headers,
            timeout=settings.http_timeout,
        )
        response.raise_for_status()
        _log_ok("Webhook disparado com sucesso / status=%s", response.status_code, extra=context)
    except requests.RequestException as exc:
        logger.error("Falha ao chamar webhook: %s", exc, extra=context)


def _process_result(
    result: CheckResult,
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> None:
    context = {"panel_id": result.panel_id, "file_name": result.file_name}

    if result.first_run:
        logger.info("Primeira captura registrada para o painel", extra=context)
        return

    if result.skip_notification:
        if result.current_snapshot.get("error") == "invalid_qvf":
            logger.warning("Snapshot invalido detectado; notificacao ignorada", extra=context)
        else:
            logger.info("Sem diferencas relevantes para notificar", extra=context)
        return

    _log_diff_details(result)

    authorized = _get_authorized(session_factory, result.panel_id, settings.default_min_permission)
    if not authorized:
        logger.warning(
            "Painel sem destinatarios autorizados (>= %s)",
            settings.default_min_permission.value,
            extra=context,
        )
        return

    if not settings.gemini_webhook_url:
        logger.warning("Webhook Gemini nao configurado; envio pulado", extra=context)
        return

    payload = _build_payload(result, authorized)
    notify_webhook(settings, payload, context)


def run_all() -> None:
    configure_logging()
    settings = load_settings()

    engine = create_engine_from_url(settings.database_url)
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)

    qvf_dir = settings.qvf_dir_path
    try:
        qvf_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.error(
            "Nao foi possivel garantir diretorio de QVF: %s",
            exc,
            extra={"panel_id": "-", "file_name": str(qvf_dir)},
        )
        return

    files = _list_qvf_files(qvf_dir)
    if not files:
        logger.info("Nenhum arquivo QVF encontrado", extra={"panel_id": "-", "file_name": str(qvf_dir)})
        return

    for path in files:
        context = {"panel_id": "-", "file_name": path.name}
        logger.info("Processando arquivo", extra=context)
        try:
            result = check_one_qvf(str(path), session_factory=session_factory)
        except FileNotFoundError:
            logger.warning("Arquivo nao encontrado", extra=context)
            continue
        except Exception as exc:
            logger.error("Falha ao processar arquivo: %s", exc, extra=context)
            continue

        if result is None:
            logger.info("Nenhuma alteracao detectada", extra=context)
            continue

        _process_result(result, settings, session_factory)


def main() -> None:
    run_all()


if __name__ == "__main__":
    main()
