from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Callable

from croniter import croniter
from sqlalchemy import select
from sqlalchemy.orm import Session

# Importa os modelos e helpers
from app.database import Panel, get_session, init_engine
from app.settings import Settings, load_settings

# Importa funções específicas necessárias
from app.main import _build_payload, _get_authorized_contacts, notify_webhook
from app.qlik_client import CheckResult, calculate_sha256, compute_diff, extract_qvf_snapshot, check_one_qvf # Importa check_one_qvf
from app.repo import Repo # Importa Repo para buscar dados

# Configuração de logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("scheduler")


def find_due_panels(session: Session) -> list[Panel]:
    """
    Encontra todos os painéis que têm um agendamento e cuja hora de notificação chegou.
    """
    now = datetime.now(timezone.utc)
    due_panels = []

    # Busca todos os painéis que possuem um agendamento definido
    stmt = select(Panel).where(Panel.schedule_cron.isnot(None))
    scheduled_panels = session.execute(stmt).scalars().all()

    logger.info(f"Verificando {len(scheduled_panels)} painéis agendados...")

    for panel in scheduled_panels:
        try:
            # Garante que schedule_cron não seja None antes de usar croniter
            if not panel.schedule_cron:
                continue

            cron = croniter(panel.schedule_cron, now)
            # A lógica é: se o horário de execução agendado *anterior*
            # é MAIS RECENTE que a última notificação enviada, então está na hora de enviar.
            # Isso evita envios duplicados se o scheduler rodar várias vezes no mesmo minuto.
            prev_run_time = cron.get_prev(datetime)

            # Verifica se a hora de rodar já passou (ou é agora)
            should_run_now = prev_run_time <= now

            # Verifica se já foi enviado neste ciclo
            already_sent_in_cycle = (
                panel.last_scheduled_notification_at is not None and
                prev_run_time <= panel.last_scheduled_notification_at
            )

            if should_run_now and not already_sent_in_cycle:
                logger.info(f"Painel '{panel.name}' (ID: {panel.id}) está agendado para agora (PrevRun: {prev_run_time}, LastSent: {panel.last_scheduled_notification_at}).")
                due_panels.append(panel)
            # else: # Debug logs (opcional)
            #     logger.debug(f"Painel '{panel.name}' (ID: {panel.id}) não agendado (PrevRun: {prev_run_time}, LastSent: {panel.last_scheduled_notification_at}, Now: {now}).")

        except Exception as e:
            logger.error(f"Erro ao verificar agendamento para painel ID {panel.id} ({panel.name}): {e}", exc_info=True)


    return due_panels

def process_and_notify_scheduled_panel(
    panel: Panel,
    settings: Settings,
    session_factory: Callable[[], Session]
):
    """
    Busca o estado atual do painel, os contactos autorizados e envia a notificação.
    Esta função é chamada pelo agendador.
    """
    log_context = {"panel_id": panel.id, "file_name": panel.file_name}
    logger.info(f"Processando notificação agendada para '{panel.name}'", extra=log_context)

    session = session_factory()
    repo = Repo(session)
    try:
        # 1. Obter o estado atual do painel (snapshot e hash)
        full_path = settings.resolve_qvf_dir() / panel.file_name
        if not full_path.is_file():
             logger.error(f"Arquivo QVF não encontrado para painel agendado '{panel.name}': {full_path}", extra=log_context)
             return # Pula este painel se o arquivo não existe

        current_hash = calculate_sha256(full_path)
        current_snapshot = extract_qvf_snapshot(full_path)

        # 2. Obter o snapshot anterior para calcular o diff (se existir)
        previous_snapshot = repo.get_panel_snapshot(panel.id)
        diff = compute_diff(previous_snapshot, current_snapshot)

        # 3. Obter contactos autorizados
        authorized_contacts = _get_authorized_contacts(session_factory, panel.id, settings.default_min_permission)
        logger.info("Encontrados %d contactos autorizados para notificação agendada", len(authorized_contacts), extra=log_context)

        if not authorized_contacts:
            logger.warning("Painel agendado sem contactos autorizados (>= %s), notificação ignorada",
                           settings.default_min_permission.value, extra=log_context)
            # Mesmo sem contactos, atualizamos o 'last_scheduled_notification_at' para não tentar de novo
            panel.last_scheduled_notification_at = datetime.now(timezone.utc)
            session.commit()
            return

        # 4. Construir o CheckResult simulado (sem modificar o original)
        # Usamos os dados que acabamos de obter
        simulated_result = CheckResult(
            panel_id=panel.id,
            panel_name=panel.name,
            file_name=panel.file_name,
            sha256=current_hash,
            previous_snapshot=previous_snapshot,
            current_snapshot=current_snapshot,
            diff=diff,
            first_run=False, # Nunca é a primeira execução para um agendamento
            skip_notification=False # Sempre queremos notificar no agendamento
        )

        # 5. Construir e enviar o payload
        payload = _build_payload(simulated_result, authorized_contacts)
        notify_webhook(settings, payload, log_context) # Usar a função de notificação existente

        # 6. Atualizar a hora da última notificação no banco *após* o envio
        # Buscamos o painel novamente na sessão para garantir que estamos atualizando o objeto correto
        panel_to_update = session.get(Panel, panel.id)
        if panel_to_update:
             panel_to_update.last_scheduled_notification_at = datetime.now(timezone.utc)
             session.commit()
             logger.info(f"Notificação agendada para '{panel.name}' enviada e hora atualizada.", extra=log_context)
        else: # Segurança extra
             logger.error(f"Não foi possível encontrar o painel ID {panel.id} para atualizar last_scheduled_notification_at", extra=log_context)
             session.rollback()


    except FileNotFoundError:
        logger.error(f"Arquivo QVF não encontrado para painel agendado '{panel.name}': {full_path}", extra=log_context)
        session.rollback() # Desfaz qualquer mudança na sessão
    except Exception as e:
        logger.error(f"Falha ao processar painel agendado '{panel.name}': {e}", extra=log_context, exc_info=True)
        session.rollback() # Desfaz qualquer mudança na sessão
    finally:
        session.close()


def run_scheduler_cycle():
    """
    Executa um ciclo do agendador: busca painéis, processa e notifica.
    """
    settings = load_settings()
    session_factory = get_session

    session = session_factory()
    try:
        due_panels = find_due_panels(session)
        # O processamento agora é feito dentro de uma função separada para cada painel
        for panel in due_panels:
             process_and_notify_scheduled_panel(panel, settings, session_factory)

    except Exception as e:
        # Captura erros ao buscar painéis (ex: problema de conexão com DB)
        logger.critical(f"Erro ao buscar painéis agendados: {e}", exc_info=True)
    finally:
        session.close()


def main():
    """
    Loop principal do agendador.
    """
    settings = load_settings()
    # Inicializa a engine do SQLAlchemy antes de começar o loop
    init_engine(settings.database_url)
    logger.info("Agendador iniciado. Verificando a cada 60 segundos...")

    while True:
        try:
            run_scheduler_cycle()
        except Exception as e:
            # Captura erros inesperados no loop principal para evitar que o scheduler pare
            logger.critical(f"Erro crítico no loop do agendador: {e}", exc_info=True)

        # Espera 60 segundos antes do próximo ciclo
        time.sleep(60)


if __name__ == "__main__":
    main()
