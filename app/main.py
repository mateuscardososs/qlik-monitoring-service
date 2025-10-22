from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

import httpx
from sqlalchemy.orm import Session
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from .database import create_all, get_session, init_engine
from .qlik_client import CheckResult, check_one_qvf
from .repo import Repo
from .settings import PermissionLevel, Settings, load_settings

# Nível de log personalizado para sucesso
OK_LEVEL = logging.INFO + 5


class MaskSecretsFilter(logging.Filter):
    """Filtro para ocultar valores sensíveis dos registos de log."""
    def __init__(self, secrets: Iterable[str]) -> None:
        super().__init__()
        self.secrets = [secret for secret in secrets if secret]

    def _mask(self, value: str) -> str:
        masked = value
        for secret in self.secrets:
            masked = masked.replace(secret, "***")
        return masked

    def filter(self, record: logging.LogRecord) -> bool:
        if not self.secrets:
            return True
        if isinstance(record.msg, str):
            record.msg = self._mask(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(self._mask(arg) if isinstance(arg, str) else arg for arg in record.args)
        for key, value in record.__dict__.items():
            if isinstance(value, str):
                record.__dict__[key] = self._mask(value)
        return True


class JsonFormatter(logging.Formatter):
    """Formatador JSON para logs estruturados."""
    def __init__(self, secrets: Iterable[str]) -> None:
        super().__init__()
        self.secrets = [secret for secret in secrets if secret]

    def _mask(self, value: str) -> str:
        masked = value
        for secret in self.secrets:
            masked = masked.replace(secret, "***")
        return masked

    def format(self, record: logging.LogRecord) -> str:
        log_dict: Dict[str, Any] = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in ("panel_id", "file_name", "hash_prefix"):
            value = getattr(record, field, None)
            if value is not None:
                log_dict[field] = value
        if record.exc_info:
            log_dict["exc_info"] = self.formatException(record.exc_info)
        
        # Garante que caracteres UTF-8 (acentos) sejam logados corretamente
        return json.dumps(log_dict, ensure_ascii=False)


class PlainFormatter(logging.Formatter):
    """Formatador de texto simples com campos contextuais."""
    template = "%(asctime)s %(levelname)s %(name)s panel_id=%(panel_id)s file=%(file_name)s %(message)s"

    def __init__(self) -> None:
        super().__init__(self.template)

    def format(self, record: logging.LogRecord) -> str:
        if not hasattr(record, "panel_id"):
            record.panel_id = "-"
        if not hasattr(record, "file_name"):
            record.file_name = "-"
        return super().format(record)


def _to_log_level(name: str) -> int:
    """Converte o nome do nível de log para o valor inteiro correspondente."""
    mapping = {
        "CRITICAL": logging.CRITICAL, "ERROR": logging.ERROR, "WARNING": logging.WARNING,
        "INFO": logging.INFO, "DEBUG": logging.DEBUG, "TRACE": 5,
    }
    return mapping.get(name.upper(), logging.INFO)


def configure_logging(settings: Settings) -> None:
    """Configura o logging estruturado para o serviço."""
    handler = logging.StreamHandler()

    if settings.log_format == "json":
        formatter = JsonFormatter([settings.scanner_token])
    else:
        formatter = PlainFormatter()

    handler.setFormatter(formatter)
    handler.addFilter(MaskSecretsFilter([settings.scanner_token]))

    root = logging.getLogger()
    root.setLevel(_to_log_level(settings.log_level))
    root.handlers.clear()
    root.addHandler(handler)

    logging.addLevelName(OK_LEVEL, "OK")


logger = logging.getLogger(__name__)


def _log_ok(message: str, *args: Any, **kwargs: Any) -> None:
    """Função auxiliar para logar mensagens de sucesso no nível OK."""
    if logger.isEnabledFor(OK_LEVEL):
        logger.log(OK_LEVEL, message, *args, **kwargs)


def _list_qvf_files(directory: Path) -> List[Path]:
    """Lista todos os arquivos .qvf num diretório."""
    return sorted(directory.glob("*.qvf"))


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


def _log_diff_details(result: CheckResult) -> None:
    """Regista os detalhes de um diff (adicionado, removido, alterado)."""
    diff = result.diff
    context = {"panel_id": result.panel_id, "file_name": result.file_name, "hash_prefix": result.sha256[:7]}
    
    added = diff.get("added", []) or []
    removed = diff.get("removed", []) or []
    changed = diff.get("changed", []) or []

    if not any([added, removed, changed]):
        logger.info("Diff vazio para o painel", extra=context)
        return

    for entry in added:
        logger.info("Ficheiro adicionado: %s (size=%s crc=%s)", entry.get("filename"), entry.get("file_size"), entry.get("crc"), extra=context)
    for entry in removed:
        logger.info("Ficheiro removido: %s (size=%s crc=%s)", entry.get("filename"), entry.get("file_size"), entry.get("crc"), extra=context)
    for entry in changed:
        before = entry.get("before", {}) or {}
        after = entry.get("after", {}) or {}
        logger.info(
            "Ficheiro alterado: %s (size %s -> %s, crc %s -> %s)",
            entry.get("filename"), before.get("file_size"), after.get("file_size"),
            before.get("crc"), after.get("crc"), extra=context,
        )


def _build_payload(result: CheckResult, authorized_contacts: Iterable[Dict[str, Optional[str]]]) -> Dict[str, Any]:
    """Monta o payload JSON para enviar ao webhook."""
    return {
        "panel": {
            "id": result.panel_id, "name": result.panel_name,
            "file_name": result.file_name, "hash": result.sha256,
        },
        "triggered_at": datetime.now(timezone.utc).isoformat(),
        "hash": result.sha256, "sha256": result.sha256,
        "previous_snapshot": result.previous_snapshot,
        "current_snapshot": result.current_snapshot,
        "diff": result.diff,
        "authorized_contacts": list(authorized_contacts),
        "instrucoes": "Gerar texto breve e executivo com mudanças (de → para) e percentuais.",
    }


def _http_timeout(settings: Settings) -> httpx.Timeout:
    """Cria um objeto de timeout para chamadas HTTP."""
    return httpx.Timeout(
        timeout=settings.http_timeout, connect=settings.http_timeout,
        read=settings.http_timeout, write=settings.http_timeout,
    )


@retry(
    stop=stop_after_attempt(5),
    wait=wait_exponential(multiplier=0.5, min=1, max=30),
    retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
)
def _post_with_retry(url: str, token: str, payload: Dict[str, Any], timeout: httpx.Timeout) -> httpx.Response:
    """Faz um POST com retentativas em caso de falha."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=utf-8",
    }
    with httpx.Client(timeout=timeout) as client:
        response = client.post(url, json=payload, headers=headers)
        response.raise_for_status()
        return response


def notify_webhook(settings: Settings, payload: Dict[str, Any], context: Dict[str, Any]) -> None:
    """Notifica o webhook com o payload de uma alteração."""
    if not settings.webhook_url:
        logger.warning("Webhook não configurado; envio ignorado", extra=context)
        return
    try:
        response = _post_with_retry(str(settings.webhook_url), settings.scanner_token, payload, _http_timeout(settings))
    except httpx.HTTPStatusError as exc:
        error_context = {
            **context,
            "status_code": exc.response.status_code,
            "webhook_response": exc.response.text[:512],
        }
        logger.error("Webhook retornou erro HTTP", extra=error_context)
        return
    except httpx.RequestError as exc:
        logger.error("Falha ao chamar webhook: %s", exc, extra=context)
        return
    _log_ok("Webhook disparado com sucesso / status=%s", response.status_code, extra=context)


def _process_result(
    result: CheckResult,
    settings: Settings,
    session_factory: Callable[[], Session],
) -> None:
    """Processa um CheckResult: regista o diff, busca contactos e notifica."""
    context = {"panel_id": result.panel_id, "file_name": result.file_name, "hash_prefix": result.sha256[:7]}
    
    if result.first_run:
        logger.info("Primeira captura registada para o painel", extra=context)
        return
    
    if result.skip_notification:
        logger.info("Sem diferenças relevantes para notificar", extra=context)
        return
    
    _log_diff_details(result)
    
    authorized_contacts = _get_authorized_contacts(session_factory, result.panel_id, settings.default_min_permission)
    logger.info("Encontrados %d contactos autorizados", len(authorized_contacts), extra=context)
    
    if not authorized_contacts:
        logger.warning(
            "Painel sem contactos autorizados (>= %s), notificação ignorada",
            settings.default_min_permission.value, extra=context,
        )
        return
    
    payload = _build_payload(result, authorized_contacts)
    notify_webhook(settings, payload, context)


def run_all(target_files: Optional[Iterable[Path]] = None) -> None:
    """Executa a varredura completa em todos os arquivos QVF."""
    settings = load_settings()
    configure_logging(settings)
    init_engine(settings.database_url)
    
    # create_all() é útil em dev, mas deve ser removido ou opcional em produção
    # A gestão do schema deve ser feita exclusivamente pelo Alembic.
    # create_all() 
    
    qvf_dir = settings.resolve_qvf_dir()
    logger.info("Varredura iniciada", extra={"panel_id": "-", "file_name": str(qvf_dir)})
    
    files: List[Path]
    if target_files:
        files = [Path(f) for f in target_files]
    else:
        files = _list_qvf_files(qvf_dir)
    
    if not files:
        logger.info("Nenhum ficheiro QVF encontrado", extra={"panel_id": "-", "file_name": str(qvf_dir)})
        return
        
    session_factory: Callable[[], Session] = get_session
    
    for path in files:
        context = {"panel_id": "-", "file_name": path.name}
        logger.info("Processando ficheiro", extra=context)
        try:
            result = check_one_qvf(str(path), session_factory=session_factory)
        except FileNotFoundError:
            logger.warning("Ficheiro não encontrado", extra=context)
            continue
        except Exception as exc: # Captura de exceções genéricas para robustez
            logger.error("Falha ao processar ficheiro: %s", exc, extra=context, exc_info=True)
            continue
            
        if result is None:
            logger.info("Nenhuma alteração detetada", extra=context)
            continue
            
        _process_result(result, settings, session_factory)


def main() -> None:
    """Ponto de entrada principal para a execução única do scanner."""
    run_all()


if __name__ == "__main__":
    main()

