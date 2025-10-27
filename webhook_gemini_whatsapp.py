from __future__ import annotations

import json
import logging
import smtplib
import time
from email.mime.text import MIMEText
from typing import Any, Dict, List, Optional

import httpx
from fastapi import Body, Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.settings import load_settings

# Carrega as configurações (incluindo SMTP e WhatsApp)
settings = load_settings()


# --- Configuração de Logging ---
# ... (código de logging omitido por brevidade - MANTENHA O SEU CÓDIGO AQUI) ...
class MaskSecretsFilter(logging.Filter):
    """Filtro que oculta valores sensíveis dos registos de log."""

    def __init__(self, secrets: List[str]) -> None:
        super().__init__()
        self.secrets = [secret for secret in secrets if secret]

    def _mask(self, value: str) -> str:
        masked = value
        for secret in self.secrets:
            # Garante que secrets não sejam None ou vazios antes de replace
            if secret:
                masked = masked.replace(secret, "***")
        return masked

    def filter(self, record: logging.LogRecord) -> bool:
        if not self.secrets:
            return True
        if isinstance(record.msg, str):
            record.msg = self._mask(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(self._mask(arg) if isinstance(arg, str) else arg for arg in record.args)
        # Itera sobre uma cópia para evitar problemas ao modificar o dicionário
        for key, value in list(record.__dict__.items()):
            if isinstance(value, str):
                record.__dict__[key] = self._mask(value)
        return True


class JsonFormatter(logging.Formatter):
    """Formatador JSON para logs estruturados."""

    def __init__(self) -> None:
        super().__init__()

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        # Campos de contexto adicionados
        for field in ("panel_id", "panel_name", "hash_prefix", "status_code", "phone", "email"):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        # Garante que caracteres UTF-8 (acentos) sejam logados corretamente
        return json.dumps(payload, ensure_ascii=False)


def _to_log_level(name: str) -> int:
    """Converte o nome do nível de log para o valor inteiro."""
    mapping = {
        "CRITICAL": logging.CRITICAL, "ERROR": logging.ERROR, "WARNING": logging.WARNING,
        "INFO": logging.INFO, "DEBUG": logging.DEBUG, "TRACE": 5,
    }
    return mapping.get(name.upper(), logging.INFO)


def configure_logging() -> None:
    """Configura o sistema de logging da aplicação."""
    handler = logging.StreamHandler()
    if settings.log_format == "json":
        formatter = JsonFormatter()
    else:
        # Formatador de texto simples para desenvolvimento
        formatter = logging.Formatter(
            "%(asctime)s %(levelname)-8s %(name)-15s %(message)s "
            "[%(panel_id)s %(panel_name)s %(hash_prefix)s]"
        )

    handler.setFormatter(formatter)

    # Lista de segredos a serem mascarados nos logs
    secrets_to_mask = [
        settings.scanner_token,
        settings.meta_permanent_token or "",
        settings.meta_phone_number_id or "",
        settings.gemini_api_key or "",
        settings.smtp_password or "", # Mascara a senha SMTP
    ]
    handler.addFilter(MaskSecretsFilter(secrets_to_mask))

    # Adiciona um filtro para incluir contexto padrão se log_format != json
    if settings.log_format != "json":
        class ContextFilter(logging.Filter):
            def filter(self, record):
                if not hasattr(record, 'panel_id'): record.panel_id = '-'
                if not hasattr(record, 'panel_name'): record.panel_name = '-'
                if not hasattr(record, 'hash_prefix'): record.hash_prefix = '-'
                return True
        handler.addFilter(ContextFilter())


    root = logging.getLogger()
    root.setLevel(_to_log_level(settings.log_level))
    root.handlers.clear()
    root.addHandler(handler)
    # Desativa logs muito verbosos de bibliotecas HTTP
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

configure_logging()
logger = logging.getLogger("webhook")

# --- Modelos Pydantic para Validação ---

class PanelInfo(BaseModel):
    """Informações sobre o painel QVF."""
    model_config = ConfigDict(extra="ignore")
    id: int
    name: Optional[str] = None # Nome amigável do painel
    file_name: str           # Nome do arquivo (GUID)
    hash: str                # Hash SHA256 atual

    @property
    def display_name(self) -> str:
        """Retorna o nome amigável ou o nome do arquivo como fallback."""
        return self.name or self.file_name


class ContactInfo(BaseModel):
    """Informações sobre um contacto autorizado."""
    model_config = ConfigDict(extra="ignore")
    phone_e164: Optional[str] = None # Número de telefone (pode ser nulo)
    email: Optional[str] = None      # Endereço de e-mail (pode ser nulo)
    permission_level: Optional[str] = None


class WebhookPayload(BaseModel):
    """Schema esperado para o payload recebido do scanner."""
    model_config = ConfigDict(extra="ignore")
    panel: PanelInfo
    triggered_at: str
    hash: str # Hash SHA256 (repetido por compatibilidade?)
    sha256: str # Hash SHA256
    previous_snapshot: Dict[str, Any] | None = None
    current_snapshot: Dict[str, Any] | None = None
    diff: Dict[str, Any] = Field(default_factory=dict)
    # A chave mudou de 'authorized_phones' para 'authorized_contacts'
    authorized_contacts: List[ContactInfo] = Field(default_factory=list)
    instrucoes: Optional[str] = None


# --- Aplicação FastAPI ---

app = FastAPI(title="Webhook Gemini + WhatsApp + E-mail")


def verify_token(authorization: str = Header(default="")) -> None:
    """Dependência FastAPI para verificar o Bearer Token."""
    expected = f"Bearer {settings.scanner_token}"
    if authorization != expected:
        logger.warning("Tentativa de acesso com token inválido.")
        raise HTTPException(status_code=401, detail="Invalid token")


# --- Lógica de Geração de Texto ---

def summarize_diff(diff: Dict[str, Any]) -> List[str]:
    """Cria um resumo textual simples das mudanças detetadas."""
    lines: List[str] = []
    # Mudanças
    for entry in diff.get("changed", []) or []:
        name = entry.get("filename")
        before = entry.get("before", {}) or {}
        after = entry.get("after", {}) or {}
        if name:
            lines.append(
                f"{name}: size {before.get('file_size')} -> {after.get('file_size')} | "
                f"CRC {before.get('crc')} -> {after.get('crc')}"
            )
    # Adições
    for entry in diff.get("added", []) or []:
        name = entry.get("filename")
        if name:
            lines.append(f"{name}: novo artefato interno")
    # Remoções
    for entry in diff.get("removed", []) or []:
        name = entry.get("filename")
        if name:
            lines.append(f"{name}: removido do pacote")
    return lines


def build_prompt(panel: PanelInfo, diff: Dict[str, Any], extra: Optional[str] = None) -> str:
    """Constrói o prompt para a API Gemini."""
    panel_name = panel.display_name
    change_lines = summarize_diff(diff)
    if not change_lines:
        change_lines = ["Atualizações internas menores (manifest/metadados)."]

    formatted = "\n".join(f"- {line}" for line in change_lines)
    prompt = f"""
Você é um assistente conciso. Escreva um resumo curto (1-3 linhas) sobre as mudanças no painel Qlik "{panel_name}".

Mudanças Detetadas:
{formatted}

Instruções: Foco no impacto para o utilizador final. Evite detalhes técnicos excessivos.
""".strip()
    if extra:
        prompt += f"\n\nInstruções Adicionais:\n{extra}"
    return prompt


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type((httpx.RequestError, httpx.HTTPStatusError)),
)
def call_gemini(prompt: str, context: Dict) -> str:
    """Chama a API Gemini para gerar o resumo."""
    if not settings.gemini_api_key:
        logger.error("GEMINI_API_KEY não configurada.", extra=context)
        raise RuntimeError("GEMINI_API_KEY não configurada")

    # --- CORREÇÃO: Usar endpoint v1beta novamente ---
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{settings.gemini_model}:generateContent?key={settings.gemini_api_key}"
    )
    # --- FIM DA CORREÇÃO ---

    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        # Configurações de geração mais conservadoras
        "generationConfig": {"temperature": 0.2, "topK": 40, "topP": 0.95, "maxOutputTokens": 150},
    }

    timeout = httpx.Timeout(settings.http_timeout)
    try:
        with httpx.Client(timeout=timeout) as client:
            logger.info("A chamar API Gemini...", extra=context)
            response = client.post(url, json=body)
            response.raise_for_status() # Lança exceção para erros HTTP 4xx/5xx
            data = response.json()
            logger.info("Resposta recebida da Gemini.", extra=context)

        # Extrai o texto da resposta (estrutura v1beta)
        candidates = data.get("candidates")
        if candidates and isinstance(candidates, list) and candidates[0].get("content", {}).get("parts"):
            return candidates[0]["content"]["parts"][0].get("text", "").strip()
        else:
             logger.error(f"Estrutura inesperada na resposta da Gemini v1beta: {data}", extra=context)
             raise RuntimeError("Estrutura inesperada na resposta da Gemini v1beta")

    except httpx.HTTPStatusError as exc:
        logger.error(f"Erro HTTP da Gemini: {exc.response.status_code} - {exc.response.text}", extra=context)
        raise
    except (KeyError, IndexError, TypeError, httpx.RequestError, RuntimeError) as exc:
        logger.error(f"Erro ao processar resposta da Gemini: {exc}", extra=context)
        if isinstance(exc, httpx.RequestError):
             raise RuntimeError("Falha na comunicação com Gemini") from exc
        else:
             raise RuntimeError("Resposta inesperada da Gemini") from exc


def build_fallback_message(panel_name: str) -> str:
    """Mensagem de fallback caso Gemini falhe."""
    return f"Atualização detetada no painel '{panel_name}'. Resumo automático indisponível."


# --- Lógica de Envio de Notificações ---
# ... (Funções _http_timeout, _post_whatsapp, _whatsapp_headers, send_whatsapp_template, send_whatsapp_text, send_email_notification omitidas por brevidade - MANTENHA AS SUAS VERSÕES CORRIGIDAS AQUI) ...
def _http_timeout() -> httpx.Timeout:
    """Cria um objeto Timeout padrão para chamadas HTTP."""
    return httpx.Timeout(settings.http_timeout)


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.5, min=1, max=8),
    # Tenta novamente apenas para erros de rede ou servidor (5xx) e Rate Limit (429)
    retry=retry_if_exception_type((httpx.RequestError, httpx.HTTPStatusError)),
)
def _post_whatsapp(payload: Dict[str, Any], headers: Dict[str, str], context: Dict) -> httpx.Response:
    """Função interna para enviar POST para a API do WhatsApp com retentativas."""
    endpoint = f"{settings.meta_api_base.rstrip('/')}/{settings.meta_api_version}/{settings.meta_phone_number_id}/messages"
    with httpx.Client(timeout=_http_timeout()) as client:
        response = client.post(endpoint, headers=headers, json=payload)

        # Verifica se a resposta indica um erro que justifica retentativa
        status_to_retry = {429, 500, 502, 503, 504}
        if response.status_code in status_to_retry:
            logger.warning(f"WhatsApp API retornou {response.status_code}, tentando novamente...", extra=context)
            raise httpx.HTTPStatusError( # Lança para ativar o @retry
                f"WhatsApp HTTP {response.status_code}", request=response.request, response=response
            )
        # Para outros erros (4xx), não tenta novamente, apenas lança o erro
        response.raise_for_status()
        return response


def _whatsapp_headers() -> Optional[Dict[str, str]]:
    """Gera os headers necessários para a API do WhatsApp."""
    if not (settings.meta_permanent_token and settings.meta_phone_number_id):
        return None
    return {
        "Authorization": f"Bearer {settings.meta_permanent_token}",
        "Content-Type": "application/json; charset=utf-8",
    }

# ----- FUNÇÕES WHATSAPP CORRIGIDAS -----
def send_whatsapp_template(to_e164: str, vars_list: List[str], context: Dict) -> Dict[str, Any]:
    """Envia uma mensagem de template do WhatsApp."""
    headers = _whatsapp_headers()
    log_context = {**context, "phone": to_e164} # Adiciona telefone ao contexto
    if headers is None:
        logger.warning("Credenciais WhatsApp não configuradas, template ignorado.", extra=log_context)
        return {"status": "skipped_no_whatsapp_credentials"}

    payload = {
        "messaging_product": "whatsapp",
        "to": to_e164,
        "type": "template",
        "template": {
            "name": settings.whatsapp_template_name,
            "language": {"code": settings.whatsapp_template_lang},
            "components": [
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": value} for value in vars_list],
                }
            ],
        },
    }

    try:
        logger.info("A enviar template WhatsApp...", extra=log_context)
        response = _post_whatsapp(payload, headers, log_context)
        # Tratamento mais robusto da resposta JSON
        response_data = response.json()
        message_id = None
        if isinstance(response_data.get("messages"), list) and response_data["messages"]:
             message_id = response_data["messages"][0].get("id")

        logger.info(f"Template WhatsApp enviado com sucesso (ID: {message_id or 'N/A'}).", extra=log_context)
        return {"status": "ok", "id": message_id, "http": response.status_code}
    except httpx.HTTPStatusError as exc:
        error_info = {
            "status": "error", "error": str(exc),
            "http": exc.response.status_code, "response": exc.response.text,
        }
        logger.error(f"Erro HTTP ao enviar template WhatsApp: {exc.response.status_code} - {exc.response.text}", extra=log_context)
        return error_info
    except httpx.RequestError as exc:
        logger.error(f"Erro de rede ao enviar template WhatsApp: {exc}", extra=log_context)
        return {"status": "error", "error": str(exc)}
    except Exception as exc: # Captura outros erros (ex: JSONDecodeError)
        logger.exception("Erro inesperado ao enviar template WhatsApp.", extra=log_context)
        return {"status": "error", "error": "Unexpected error", "details": str(exc)}

def send_whatsapp_text(to_e164: str, panel_name: str, resumo: str, top3: str, hash_curto: str, ts_local: str, context: Dict) -> Dict[str, Any]:
    """Envia uma mensagem de texto simples do WhatsApp (fallback)."""
    headers = _whatsapp_headers()
    log_context = {**context, "phone": to_e164} # Adiciona telefone ao contexto
    if headers is None:
        logger.warning("Credenciais WhatsApp não configuradas, texto ignorado.", extra=log_context)
        return {"status": "skipped_no_whatsapp_credentials"}

    body_text = (
        f"Atualização no QVF *{panel_name}*\n\n"
        f"Mudanças:\n{top3}\n\n"
        f"Resumo:\n{resumo}\n\n"
        f"Hash: {hash_curto} | {ts_local}"
    )
    # Garante que a mensagem não exceda o limite do WhatsApp (4096 caracteres)
    body_text = body_text[:4090] + "..." if len(body_text) > 4096 else body_text


    payload = {
        "messaging_product": "whatsapp",
        "to": to_e164,
        "type": "text",
        "text": {"body": body_text},
    }

    try:
        logger.info("A enviar mensagem de texto WhatsApp (fallback)...", extra=log_context)
        response = _post_whatsapp(payload, headers, log_context)
        # Tratamento mais robusto da resposta JSON
        response_data = response.json()
        message_id = None
        if isinstance(response_data.get("messages"), list) and response_data["messages"]:
             message_id = response_data["messages"][0].get("id")

        logger.info(f"Texto WhatsApp (fallback) enviado com sucesso (ID: {message_id or 'N/A'}).", extra=log_context)
        return {"status": "ok", "id": message_id, "http": response.status_code}
    except httpx.HTTPStatusError as exc:
        error_info = {
            "status": "error", "error": str(exc),
            "http": exc.response.status_code, "response": exc.response.text,
        }
        logger.error(f"Erro HTTP ao enviar texto WhatsApp: {exc.response.status_code} - {exc.response.text}", extra=log_context)
        return error_info
    except httpx.RequestError as exc:
        logger.error(f"Erro de rede ao enviar texto WhatsApp: {exc}", extra=log_context)
        return {"status": "error", "error": str(exc)}
    except Exception as exc: # Captura outros erros (ex: JSONDecodeError)
        logger.exception("Erro inesperado ao enviar texto WhatsApp.", extra=log_context)
        return {"status": "error", "error": "Unexpected error", "details": str(exc)}
# ----- FIM DAS FUNÇÕES WHATSAPP -----


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type(smtplib.SMTPException), # Tenta novamente para erros SMTP
)
def send_email_notification(to_email: str, subject: str, body_html: str, context: Dict) -> Dict[str, Any]:
    """Envia a notificação por e-mail usando SMTP."""
    log_context = {**context, "email": to_email} # Adiciona email ao contexto

    if not all([settings.smtp_host, settings.smtp_port, settings.smtp_username, settings.smtp_password, settings.email_from_address]):
        logger.warning("Configuração SMTP incompleta, e-mail ignorado.", extra=log_context)
        return {"status": "skipped_smtp_config"}

    msg = MIMEText(body_html, 'html', 'utf-8')
    msg['Subject'] = subject
    msg['From'] = settings.email_from_address
    msg['To'] = to_email

    server: smtplib.SMTP | None = None # Inicializa server como None
    try:
        logger.info(f"A conectar ao servidor SMTP {settings.smtp_host}:{settings.smtp_port}...", extra=log_context)
        smtp_timeout = settings.http_timeout # Reusa o timeout HTTP
        if settings.smtp_use_tls:
            # Conexão STARTTLS (porta 587 geralmente)
            server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=smtp_timeout)
            server.ehlo()
            server.starttls()
            server.ehlo()
        else:
            # Conexão SSL direta (porta 465 geralmente)
            server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=smtp_timeout)
            server.ehlo()

        logger.info("A autenticar utilizador SMTP...", extra=log_context)
        server.login(settings.smtp_username, settings.smtp_password)

        logger.info("A enviar e-mail...", extra=log_context)
        server.sendmail(settings.email_from_address, [to_email], msg.as_string())
        logger.info("E-mail enviado com sucesso.", extra=log_context)
        # server.quit() # Movido para o finally
        return {"status": "ok"}

    except smtplib.SMTPAuthenticationError as exc:
        logger.error(f"Erro de autenticação SMTP: {exc}", extra=log_context)
        return {"status": "error", "error": "SMTP Authentication Error", "details": str(exc)}
    except smtplib.SMTPException as exc:
        logger.error(f"Erro SMTP: {exc}", extra=log_context)
        # Lança a exceção para que o @retry possa tentar novamente
        raise
    except Exception as exc: # Captura outros erros inesperados (rede, timeout, etc.)
        logger.error(f"Erro inesperado ao enviar e-mail: {exc}", extra=log_context, exc_info=True)
        return {"status": "error", "error": "Unexpected email error", "details": str(exc)}
    finally:
         # Garante que a conexão seja fechada mesmo se ocorrer um erro
         if server:
             try:
                 server.quit()
             except smtplib.SMTPServerDisconnected:
                 pass # Ignora se já estiver desconectado
             except Exception as e:
                 logger.warning(f"Erro ao fechar conexão SMTP: {e}", extra=log_context)

# --- Endpoint Principal ---

@app.get("/health", include_in_schema=False)
def health() -> Dict[str, str]:
    """Endpoint simples de health check."""
    return {"status": "ok"}


@app.post("/enviar", summary="Recebe notificação e dispara mensagens")
async def enviar(
    payload: WebhookPayload = Body(...),
    _: None = Depends(verify_token),
) -> Dict[str, Any]:
    """
    Endpoint principal que recebe o payload do scanner, gera resumo
    e envia notificações por WhatsApp e E-mail.
    """
    panel = payload.panel
    panel_name = panel.display_name
    hash_hex = panel.hash or payload.sha256 or ""

    # Contexto para todos os logs desta requisição
    log_context = {
        "panel_id": panel.id,
        "panel_name": panel_name,
        "hash_prefix": hash_hex[:7] if hash_hex else "-",
    }
    logger.info("A processar webhook para o painel", extra=log_context)

    # 1. Gerar Resumo com Gemini (ou fallback)
    prompt = build_prompt(panel, payload.diff, extra=payload.instrucoes)
    try:
        resumo = call_gemini(prompt, log_context)
    except Exception as exc:
        logger.warning(f"Falha ao gerar texto com Gemini: {exc}", extra=log_context)
        resumo = build_fallback_message(panel_name)

    # 2. Preparar dados comuns para as mensagens
    changes = summarize_diff(payload.diff)
    top3 = "\n".join(f"- {item}" for item in changes[:3]) or "- Atualizações internas"
    if len(changes) > 3:
        top3 += f"\n(+{len(changes) - 3} outras)"

    hash_curto = hash_hex[:7] if hash_hex else "-"
    ts_local = time.strftime("%Y-%m-%d %H:%M") # Formato mais curto

    # 3. Determinar lista de contactos
    contacts = payload.authorized_contacts
    # Fallback para telefone de destino se a lista vier vazia
    if not contacts and settings.destination_phone:
        logger.warning("Lista de contactos vazia, usando DESTINATION_PHONE como fallback.", extra=log_context)
        contacts = [ContactInfo(phone_e164=settings.destination_phone)]

    # 4. Enviar notificações para cada contacto
    deliveries: List[Dict[str, Any]] = []
    for contact in contacts:
        contact_deliveries = {} # Para agrupar resultados por contacto

        # Enviar WhatsApp se houver número
        if contact.phone_e164:
            vars_list = [panel_name, top3, resumo[:900], hash_curto, ts_local] # Limita resumo para template
            template_result = send_whatsapp_template(contact.phone_e164, vars_list, log_context)
            contact_deliveries["whatsapp_template"] = template_result
            # Se template falhou, tenta texto simples como fallback
            if template_result.get("status") != "ok":
                logger.warning("Falha ao enviar template WhatsApp, tentando texto...", extra={**log_context, "phone": contact.phone_e164})
                text_result = send_whatsapp_text(contact.phone_e164, panel_name, resumo[:1000], top3, hash_curto, ts_local, log_context)
                contact_deliveries["whatsapp_text_fallback"] = text_result

        # Enviar E-mail se houver endereço
        if contact.email:
            email_subject = f"Atualização no Painel Qlik: {panel_name}"
            # --- CORREÇÃO DA F-STRING ---
            newline_char = '\n' # Define a quebra de linha fora da f-string
            resumo_html = resumo.replace(newline_char, '<br>') # Faz a substituição fora da f-string
            email_body_html = f"""
            <html>
            <head>
                <style>
                    body {{ font-family: sans-serif; line-height: 1.6; }}
                    h2 {{ color: #2E7D32; border-bottom: 1px solid #ccc; padding-bottom: 5px;}}
                    pre {{ background-color: #f5f5f5; padding: 10px; border-radius: 4px; white-space: pre-wrap; word-wrap: break-word; }}
                    small {{ color: #757575; }}
                    hr {{ border: 0; border-top: 1px solid #eee; }}
                </style>
            </head>
            <body>
                <p>Uma atualização foi detetada no painel QVF <strong>{panel_name}</strong>.</p>
                <h2>Resumo das Mudanças</h2>
                <p>{resumo_html}</p>
                <h2>Detalhes</h2>
                <pre>{top3}</pre>
                <hr>
                <p><small>Hash: {hash_curto} | Data: {ts_local}</small></p>
            </body>
            </html>
            """
            # --- FIM DA CORREÇÃO ---
            email_result = send_email_notification(contact.email, email_subject, email_body_html, log_context)
            contact_deliveries["email"] = email_result

        # Adiciona os resultados deste contacto à lista geral
        if contact_deliveries:
             deliveries.append({
                 "contact_info": {"phone": contact.phone_e164, "email": contact.email},
                 "results": contact_deliveries
             })

    # 5. Compilar resposta final
    logger.info("Processamento do webhook concluído.", extra=log_context)
    return {
        "status": "completed",
        "panel_info": panel.model_dump(), # Usa model_dump() em vez de dict()
        "summary_generated": resumo,
        "deliveries": deliveries,
    }

# --- Execução Local (para testes) ---
# Este bloco não é executado quando o Uvicorn carrega a aplicação
if __name__ == "__main__": # pragma: no cover
    import uvicorn
    logger.info("A iniciar servidor Uvicorn para desenvolvimento local...")
    # Configura host='0.0.0.0' para ser acessível na rede local se necessário
    uvicorn.run("webhook_gemini_whatsapp:app", host="127.0.0.1", port=8001, reload=True)