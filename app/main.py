from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

import httpx
from fastapi import FastAPI
# Adiciona a importação 'select' que estava em falta
from sqlalchemy import select
from sqlalchemy.orm import Session
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

# Importa database helpers
from .database import create_all, get_session, init_engine
# Importa funções Qlik
from .qlik_client import CheckResult, check_one_qvf, calculate_sha256, compute_diff, extract_qvf_snapshot
# Importa Repo
from .repo import Repo
# Importa Settings utilitários
from .settings import PermissionLevel, Settings, load_settings

# Nível de log personalizado para sucesso
OK_LEVEL = logging.INFO + 5


class MaskSecretsFilter(logging.Filter):
    """Filtro para ocultar valores sensíveis dos registos de log."""
    # Instancia settings uma vez para obter os segredos iniciais
    def __init__(self, secrets_list: List[Optional[str]]) -> None:
        super().__init__()
        self.secrets = [s for s in secrets_list if s] # Remove None ou vazios

    def _mask(self, value: str) -> str:
        masked = value
        for secret in self.secrets:
            if secret: masked = masked.replace(secret, "***")
        return masked

    def filter(self, record: logging.LogRecord) -> bool:
        if not self.secrets: return True
        if isinstance(record.msg, str): record.msg = self._mask(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(self._mask(arg) if isinstance(arg, str) else arg for arg in record.args)
        for key, value in list(record.__dict__.items()):
            if isinstance(value, str): record.__dict__[key] = self._mask(value)
        return True


class JsonFormatter(logging.Formatter):
    """Formatador JSON para logs estruturados."""
    def __init__(self) -> None: super().__init__(datefmt='%Y-%m-%d %H:%M:%S,%f')
    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(sep='T', timespec='milliseconds'),
            "level": record.levelname, "logger": record.name, "message": record.getMessage(),
        }
        for field in ("panel_id", "file_name", "hash_prefix", "status_code", "webhook_response"): # Adicionado webhook_response
            if value := getattr(record, field, None): payload[field] = value
        if record.exc_info: payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class PlainFormatter(logging.Formatter):
    """Formatador de texto simples com campos contextuais."""
    template = "%(asctime)s %(levelname)-8s %(name)-15s %(message)s [%(panel_id)s %(file_name)s %(hash_prefix)s]"
    def __init__(self) -> None: super().__init__(self.template, datefmt='%Y-%m-%d %H:%M:%S')
    def format(self, record: logging.LogRecord) -> str:
        # Garante que campos contextuais existam para o formatador
        for field in ("panel_id", "file_name", "hash_prefix"):
             if not hasattr(record, field): setattr(record, field, '-')
        return super().format(record)


def _to_log_level(name: str) -> int:
    """Converte o nome do nível de log para o valor inteiro correspondente."""
    mapping = {"CRITICAL": 50, "ERROR": 40, "WARNING": 30, "INFO": 20, "DEBUG": 10, "TRACE": 5}
    return mapping.get(name.upper(), logging.INFO)


# Modificado para aceitar settings como argumento
def configure_logging(settings: Settings) -> None:
    """Configura o logging estruturado para o serviço."""
    log_level = _to_log_level(settings.log_level)
    handler = logging.StreamHandler()

    if settings.log_format == "json":
        formatter = JsonFormatter()
    else:
        formatter = PlainFormatter()

    handler.setFormatter(formatter)
    
    # Obtem segredos do objeto settings passado
    secrets_to_mask = [settings.scanner_token or ""] # Adicionar outros se necessário
    handler.addFilter(MaskSecretsFilter(secrets_to_mask))

    # Adiciona filtro de contexto apenas para formato 'plain'
    if settings.log_format != "json":
        class ContextFilter(logging.Filter):
            def filter(self, record):
                for field in ("panel_id", "file_name", "hash_prefix"):
                    if not hasattr(record, field): setattr(record, field, '-')
                return True
        handler.addFilter(ContextFilter())

    root = logging.getLogger()
    root.setLevel(log_level)
    for h in root.handlers[:]: root.removeHandler(h) # Limpa handlers antigos
    root.addHandler(handler)

    logging.addLevelName(OK_LEVEL, "OK")
    # Reduz verbosidade
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)


# Logger global inicializado
logger = logging.getLogger("app.main") # Logger específico do módulo


def _log_ok(message: str, *args: Any, **kwargs: Any) -> None:
    if logger.isEnabledFor(OK_LEVEL): logger.log(OK_LEVEL, message, *args, **kwargs)

def _list_qvf_files(directory: Path) -> List[Path]:
    """Lista ficheiros candidatos (nao .lock e nao diretórios)."""
    try:
        all_files = directory.glob("*")
        # Filtra ficheiros que nao são diretórios e nao terminam em .lock
        qvf_files = [f for f in all_files if f.is_file() and not f.name.lower().endswith(".lock")]
        logger.debug(f"Encontrados {len(qvf_files)} ficheiros candidatos em {directory}")
        return sorted(qvf_files)
    except OSError as e:
        logger.error(f"Não foi possível listar ficheiros em {directory}: {e}")
        return []

# Função renomeada e busca emails
def _get_authorized_contacts(
    session_factory: Callable[[], Session],
    panel_id: int,
    min_level: PermissionLevel,
) -> List[Dict[str, Optional[str]]]:
    """Busca os contactos autorizados (telefone e/ou e-mail) para um painel."""
    session = session_factory()
    try:
        repo = Repo(session)
        # Chama a função correta do repo
        return repo.get_authorized_contacts(panel_id, min_level)
    finally:
        session.close()


def _log_diff_details(result: CheckResult) -> None:
    """Regista os detalhes de um diff (adicionado, removido, alterado)."""
    diff=result.diff; ctx={"panel_id":result.panel_id,"file_name":result.file_name,"hash_prefix":result.sha256[:7]}
    added=diff.get("added",[])or[]; removed=diff.get("removed",[])or[]; changed=diff.get("changed",[])or[]
    if not any([added,removed,changed]): logger.info("Diff vazio",extra=ctx); return
    for e in added: logger.info(f"Ficheiro ADD: {e.get('filename')} (sz={e.get('file_size')})",extra=ctx)
    for e in removed: logger.info(f"Ficheiro DEL: {e.get('filename')}",extra=ctx)
    for e in changed:
        b=e.get("before",{})or{}; a=e.get("after",{})or{}
        logger.info(f"Ficheiro CHG: {e.get('filename')} (sz {b.get('file_size')}->{a.get('file_size')})",extra=ctx)


def _build_payload(result: CheckResult, authorized_contacts: Iterable[Dict[str, Optional[str]]]) -> Dict[str, Any]:
    """Monta o payload JSON para enviar ao webhook."""
    return {
        "panel": {"id":result.panel_id,"name":result.panel_name,"file_name":result.file_name,"hash":result.sha256},
        "triggered_at": datetime.now(timezone.utc).isoformat(),
        "hash": result.sha256, "sha256": result.sha256,
        "previous_snapshot": result.previous_snapshot, "current_snapshot": result.current_snapshot,
        "diff": result.diff,
        "authorized_contacts": list(authorized_contacts), # Chave correta
        "instrucoes": "Gerar texto breve e executivo com mudanças (de → para) e percentuais.",
    }


def _http_timeout(settings: Settings) -> httpx.Timeout:
    """Cria um objeto de timeout para chamadas HTTP."""
    return httpx.Timeout(settings.http_timeout)


@retry( stop=stop_after_attempt(5), wait=wait_exponential(multiplier=0.5, min=1, max=30), retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)))
def _post_with_retry(url: str, token: str, payload: Dict[str, Any], timeout: httpx.Timeout) -> httpx.Response:
    """Faz um POST com retentativas em caso de falha."""
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"}
    with httpx.Client(timeout=timeout) as client:
        response = client.post(url, json=payload, headers=headers)
        # Lança exceção para retentativa apenas em erros 5xx
        if response.status_code >= 500:
             response.raise_for_status()
        return response


def notify_webhook(settings: Settings, payload: Dict[str, Any], context: Dict[str, Any]) -> None:
    """Notifica o webhook com o payload de uma alteração."""
    if not settings.webhook_url: logger.warning("Webhook nao configurado", extra=context); return
    try:
        response = _post_with_retry(str(settings.webhook_url), settings.scanner_token, payload, _http_timeout(settings))
        # Verifica se a resposta foi bem-sucedida (2xx)
        if 200 <= response.status_code < 300:
            _log_ok(f"Webhook notificado com sucesso (Status: {response.status_code})", extra=context)
        else:
            # Regista erros 4xx (ex: 401, 422) que nao causaram retentativa
            error_context = {**context, "status_code": response.status_code, "webhook_response": response.text[:512]}
            logger.error(f"Webhook retornou erro HTTP {response.status_code} (sem retentativa)", extra=error_context)

    # Erros que esgotaram as retentativas (5xx ou TransportError)
    except httpx.HTTPStatusError as exc:
        error_context = {**context, "status_code": exc.response.status_code, "webhook_response": exc.response.text[:512]}
        logger.error(f"Webhook retornou erro HTTP {exc.response.status_code} após retentativas", extra=error_context)
    except httpx.TransportError as exc:
        logger.error(f"Falha de transporte ao chamar webhook após retentativas: {exc}", extra=context)
    except Exception as exc: # Captura outros erros inesperados
        logger.error(f"Erro inesperado ao notificar webhook: {exc}", extra=context, exc_info=True)


def _process_result(
    result: CheckResult,
    settings: Settings, # Recebe settings
    session_factory: Callable[[], Session],
) -> None:
    """Processa um CheckResult: regista o diff, busca contactos e notifica."""
    context = {"panel_id": result.panel_id, "file_name": result.file_name, "hash_prefix": result.sha256[:7]}
    if result.first_run: logger.info("Primeira captura registada", extra=context); return
    if result.skip_notification: logger.info("Sem diferenças relevantes", extra=context); return
    _log_diff_details(result)
    # Usa a função correta
    authorized_contacts = _get_authorized_contacts(session_factory, result.panel_id, settings.default_min_permission)
    logger.info(f"Encontrados {len(authorized_contacts)} contactos autorizados", extra=context)
    if not authorized_contacts:
        logger.warning(f"Nenhum contacto autorizado (>= {settings.default_min_permission.value}), notificação ignorada", extra=context)
        return
    # Passa o objeto settings para a notificação
    payload = _build_payload(result, authorized_contacts)
    notify_webhook(settings, payload, context)


def run_all(settings: Settings, target_files: Optional[Iterable[Path]] = None) -> None:
    """Executa a varredura completa em todos os arquivos QVF."""
    # Settings já são carregadas e passadas para esta função
    
    try:
        session_factory: Callable[[], Session] = get_session
        # Confirma que a DB está acessível
        with session_factory() as s: s.execute(select(1))
    except Exception as e:
         logger.critical(f"Erro FATAL ao conectar à base de dados: {e}. Encerrando varredura.", exc_info=True)
         return

    qvf_dir = settings.resolve_qvf_dir()
    if not qvf_dir.is_dir():
         logger.error(f"Diretório QVF nao encontrado: {qvf_dir}. Encerrando varredura.")
         return

    logger.info(f"Varredura iniciada em: {qvf_dir}", extra={"panel_id": "-", "file_name": str(qvf_dir), "hash_prefix": "-"})

    files: List[Path] = [Path(f) for f in target_files] if target_files else _list_qvf_files(qvf_dir)
    if not files: logger.info(f"Nenhum ficheiro candidato encontrado em {qvf_dir}", extra={"panel_id": "-", "file_name": str(qvf_dir), "hash_prefix": "-"} ); return

    processed_count = 0
    changed_count = 0

    for path in files:
        context = {"panel_id": "-", "file_name": path.name, "hash_prefix": "-"}
        logger.info(f"Processando ficheiro: {path.name}", extra=context)
        try:
            # Passa a session factory para check_one_qvf
            result = check_one_qvf(str(path), session_factory=session_factory)
            processed_count += 1
        except FileNotFoundError: logger.warning(f"Ficheiro nao encontrado durante processamento: {path.name}", extra=context); continue
        except Exception as exc: logger.error(f"Falha ao processar ficheiro: {path.name}: {exc}", extra=context, exc_info=True); continue

        if result is None:
            logger.info(f"Nenhuma alteração detetada para {path.name}", extra=context)
            continue
        else:
             changed_count +=1
             # Passa o objeto settings para _process_result
             _process_result(result, settings, session_factory)

    logger.info(f"Varredura concluída. Processados: {processed_count}, Alterados: {changed_count}", extra={"panel_id": "-", "file_name": str(qvf_dir), "hash_prefix": "-"})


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


# --- Ponto de Entrada para Execucao Unica ---
def main(run_once: bool = False, target_files: Optional[List[Path]] = None) -> None:
    """Ponto de entrada principal via linha de comando."""
    try:
        settings = _bootstrap_settings()
    except Exception as exc:  # pragma: no cover - falhas criticas de bootstrap
        logging.basicConfig(level=logging.ERROR, format="%(asctime)s %(levelname)s %(message)s")
        logging.critical(f"Erro FATAL ao carregar configuracoes: {exc}. Encerrando.", exc_info=True)
        exit(1)

    print(f"--- Executando Scanner (run once) em {settings.qvf_dir} ---")
    run_all(settings=settings, target_files=target_files)
    print("--- Scanner (run once) concluido ---")


def create_app() -> FastAPI:
    """Fabrica de aplicacao FastAPI para integrar o scanner em outros servicos."""
    app = FastAPI(title="QVF Scanner Service")

    @app.on_event("startup")
    async def _startup() -> None:
        _bootstrap_settings()

    return app


if __name__ == "__main__":
    # Permite execucao como script `python -m app.main`
    import argparse
    parser = argparse.ArgumentParser(description="Scanner de QVF (Execucao Unica).")
    # Adiciona --run-once mas nao o usamos para mudar a logica, main sempre e run-once
    parser.add_argument('--run-once', action='store_true', help='Executa a varredura uma vez e sai (comportamento padrao).')
    args = parser.parse_args()
    
    main(run_once=True)
