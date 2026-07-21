# qlik/watch.py
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict

from dotenv import load_dotenv

load_dotenv()

from configs.settings import PermissionLevel, Settings, load_settings
from qlik.engine_client import QlikEngineClient
from qlik.notification_service import WebhookNotificationService
from qlik.payload_builder import build_webhook_payload
from qlik.qlik_client import build_check_result_from_engine_snapshot
from qlik.semantic_snapshot import capture_semantic_snapshot, resolve_dynamic_filter_tokens
from qlik.semantic_diff import compute_semantic_diff
from qlik.scanner import _get_authorized_contacts
from utils.repo import Repo
from utils.database import PanelObject, get_session, init_engine
from utils.notification_control import automatic_pause_reason, get_notification_control
from utils.system_status import finish_run, start_run

logger = logging.getLogger("watch_engine")


def _snapshot_from_engine(engine: QlikEngineClient, app_id: str, object_id: str | None = None) -> Dict[str, Any]:
    """
    Monta um snapshot simples a partir da Engine API.

    Ajuste o conteúdo conforme os métodos disponíveis no QlikEngineClient.
    """
    objects = engine.list_kpi_objects(app_id)
    if object_id:
        objects = [obj for obj in objects if str(obj.get("id") or "") == object_id]

    captured_at = datetime.now(timezone.utc).isoformat()
    manifest: list[Dict[str, Any]] = []

    for obj in objects:
        manifest.append(
            {
                "id": obj.get("id"),
                "type": obj.get("type"),
                "title": obj.get("title"),
                "definition": obj.get("definition"),
                "value": obj.get("value"),
            }
        )

    return {
        "manifest": manifest,
        "captured_at": captured_at,
        "source": "engine",
        "app_id": app_id,
    }


def _semantic_entry_matches(value: Any, object_id: str) -> bool:
    if not isinstance(value, dict):
        return False
    if str(value.get("id") or "") == object_id:
        return True
    nested = value.get("value")
    if isinstance(nested, dict) and str(nested.get("id") or "") == object_id:
        return True
    return False


def _filter_semantic_snapshot(snapshot: Dict[str, Any] | None, object_id: str | None) -> Dict[str, Any] | None:
    if not snapshot or not object_id:
        return snapshot

    def _filter_map(data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        return {
            key: value
            for key, value in data.items()
            if str(key) == object_id or _semantic_entry_matches(value, object_id)
        }

    output: Dict[str, Any] = {}
    for key, value in snapshot.items():
        if key == "baseline":
            output[key] = _filter_map(value)
        elif key == "scenarios" and isinstance(value, dict):
            output[key] = {name: _filter_map(items) for name, items in value.items()}
        else:
            output[key] = value
    return output


def _rule_object_is_active(repo: Repo, panel_id: int, object_id: str | None) -> bool:
    if not object_id:
        return True
    row = (
        repo.session.query(PanelObject)
        .filter(PanelObject.panel_id == panel_id)
        .filter(PanelObject.object_id == object_id)
        .one_or_none()
    )
    return bool(row and row.is_active)


def _should_fire(rule, now: datetime) -> bool:
    """Verifica se já passou o intervalo mínimo para disparar de novo."""
    interval_seconds = int(getattr(rule, "interval_seconds", 0) or 0)
    if interval_seconds <= 0:
        return True
    if rule.last_sent_at is None:
        return True
    delta = (now - rule.last_sent_at).total_seconds()
    return delta >= interval_seconds


def _rule_decision_details(rule, now: datetime) -> Dict[str, Any]:
    last_sent_at = getattr(rule, "last_sent_at", None)
    interval_seconds = getattr(rule, "interval_seconds", None)
    delta_seconds = None
    if last_sent_at is not None:
        delta_seconds = (now - last_sent_at).total_seconds()
    return {
        "last_sent_at": last_sent_at.isoformat() if getattr(last_sent_at, "isoformat", None) else None,
        "interval_seconds": interval_seconds,
        "delta_seconds": delta_seconds,
        "should_fire": _should_fire(rule, now),
    }


def _should_notify(check_result, rule) -> bool:
    """Decide se deve notificar considerando diff e configuração da regra."""
    send_if_no_change = bool(getattr(rule, "send_if_no_change", False))
    return (not check_result.skip_notification) or send_if_no_change


def _build_context(check_result) -> Dict[str, Any]:
    return {
        "panel_id": check_result.panel_id,
        "panel_name": check_result.panel_name,
        "hash_prefix": (check_result.sha256 or "")[:7] or "-",
    }


def process_once(settings: Settings, service: WebhookNotificationService) -> None:
    """
    Um ciclo de checagem:

    - Busca regras em panel_notification_rules.
    - Para cada painel com qlik_app_id:
        - Consulta Engine API
        - Gera snapshot
        - Calcula diff com snapshot anterior
        - Se houver diff e respeitar intervalo, chama webhook
        - Atualiza last_sent_at
    """
    repo = Repo()
    engine = QlikEngineClient(settings)
    run_id = start_run("watcher")
    run_status = "success"
    run_error = None

    try:
        control = get_notification_control(repo.session)
        if control.notifications_paused:
            logger.info("Watcher verificado, mas notificacoes automaticas estao pausadas globalmente")
            return
        rules = repo.get_notification_rules()
        now = datetime.now(timezone.utc)

        logger.info(
            "Iniciando ciclo de notificacao (regras=%d)",
            len(rules),
        )

        for rule, panel in rules:
            if str(getattr(rule, "frequency", "") or "").lower() != "on_change_only":
                logger.info(
                    "Regra ignorada pelo watcher; frequencia pertence ao scheduler",
                    extra={"panel_id": panel.id, "frequency": getattr(rule, "frequency", None)},
                )
                continue
            if getattr(panel, "schedule_cron", None):
                logger.info(
                    "Regra ignorada pelo watcher; painel possui cron prioritario",
                    extra={"panel_id": panel.id, "schedule_cron": panel.schedule_cron},
                )
                continue
            rule.last_checked_at = now
            pause_reason = automatic_pause_reason(repo.session, panel=panel, rule=rule)
            if pause_reason:
                logger.info(
                    "Regra verificada, mas notificacao esta pausada",
                    extra={"panel_id": panel.id, "panel_name": panel.name, "pause_reason": pause_reason},
                )
                continue
            rule_object_id = str(getattr(rule, "object_id", "") or "").strip() or None
            if not _rule_object_is_active(repo, panel.id, rule_object_id):
                logger.info(
                    "Regra ignorada porque o objeto esta ausente ou inativo",
                    extra={"panel_id": panel.id, "panel_name": panel.name, "object_id": rule_object_id},
                )
                continue
            rule_details = _rule_decision_details(rule, now)
            logger.info(
                "Avaliando regra do painel panel_id=%s panel_name=%s qlik_app_id=%s last_sent_at=%s interval_seconds=%s delta_seconds=%s should_fire=%s",
                panel.id,
                panel.name,
                panel.qlik_app_id,
                rule_details["last_sent_at"],
                rule_details["interval_seconds"],
                rule_details["delta_seconds"],
                rule_details["should_fire"],
            )
            if not panel.qlik_app_id:
                logger.info(
                    "Painel sem qlik_app_id, ignorando",
                    extra={"panel_id": panel.id, "panel_name": panel.name},
                )
                continue

            logger.info(
                "Verificando painel via Engine",
                extra={
                    "panel_id": panel.id,
                    "panel_name": panel.name,
                    "qlik_app_id": panel.qlik_app_id,
                },
            )

            try:
                current_snapshot = _snapshot_from_engine(engine, panel.qlik_app_id, object_id=rule_object_id)
            except Exception as exc:
                logger.exception(
                    "Falha ao obter snapshot da Engine",
                    extra={
                        "panel_id": panel.id,
                        "panel_name": panel.name,
                        "qlik_app_id": panel.qlik_app_id,
                        "error": str(exc),
                    },
                )
                continue

            # Captura snapshot semântico (baseline + cenários) para usar filtros no email
            semantic_snapshot = None
            semantic_diff = None
            engine_sem = None
            try:
                previous_semantic = repo.get_semantic_snapshot(panel.id)
                engine_sem = QlikEngineClient(settings)
                semantic_snapshot = capture_semantic_snapshot(panel.id, engine_sem)
                if semantic_snapshot:
                    semantic_snapshot = _filter_semantic_snapshot(semantic_snapshot, rule_object_id)
                    semantic_diff = compute_semantic_diff(previous_semantic, semantic_snapshot)
                    repo.upsert_semantic_snapshot(panel.id, semantic_snapshot)
            except Exception as exc:
                logger.error(
                    "Falha ao capturar snapshot semantico (filtros)",
                    extra={
                        "panel_id": panel.id,
                        "panel_name": panel.name,
                        "error": str(exc),
                    },
                )
                continue
            finally:
                if engine_sem:
                    try:
                        engine_sem.close()
                    except Exception:
                        pass

            check_result = build_check_result_from_engine_snapshot(
                session=repo.session,
                panel_id=panel.id,
                panel_name=panel.name,
                qlik_app_id=panel.qlik_app_id,
                current_snapshot=current_snapshot,
            )
            logger.info(
                "Diff avaliado panel_id=%s panel_name=%s skip_notification=%s diff_counts=%s",
                panel.id,
                panel.name,
                check_result.skip_notification,
                {
                    "added": len(check_result.diff.get("added", []) or []),
                    "removed": len(check_result.diff.get("removed", []) or []),
                    "changed": len(check_result.diff.get("changed", []) or []),
                },
            )

            if not _should_notify(check_result, rule):
                logger.info(
                    "Sem alteracoes relevantes para notificar",
                    extra={
                        "panel_id": panel.id,
                        "panel_name": panel.name,
                    },
                )
                continue

            if not rule_details["should_fire"]:
                logger.info(
                    "Captura concluida, mas notificacao bloqueada pela regra de intervalo",
                    extra={
                        "panel_id": panel.id,
                        "panel_name": panel.name,
                        "last_sent_at": rule_details["last_sent_at"],
                        "interval_seconds": rule_details["interval_seconds"],
                        "delta_seconds": rule_details["delta_seconds"],
                    },
                )
                continue
            if check_result.skip_notification and getattr(rule, "send_if_no_change", False):
                logger.info(
                    "Enviando mesmo sem diff por configuracao da regra",
                    extra={"panel_id": panel.id, "panel_name": panel.name},
                )

            min_level = PermissionLevel.from_string(
                getattr(panel, "min_permission_level", None),
                default=settings.default_min_permission,
            )
            authorized_contacts = _get_authorized_contacts(
                get_session, panel.id, min_level
            )
            if not authorized_contacts:
                logger.warning(
                    "Nenhum contacto autorizado (>= %s), notificacao ignorada",
                    min_level.value,
                    extra={"panel_id": panel.id, "panel_name": panel.name},
                )
                continue

            resolved_filters = resolve_dynamic_filter_tokens(panel.filter_config or {})
            payload = build_webhook_payload(
                check_result,
                authorized_contacts,
                semantic_snapshot=semantic_snapshot,
                semantic_diff=semantic_diff,
                notification_channel=getattr(rule, "channel", None),
                rule_object_id=rule_object_id,
                notification_rule_id=rule.panel_id,
                reference_period=f"change:{check_result.sha256}",
                trigger_type="watcher",
                filter_config=panel.filter_config,
                resolved_filter_config=resolved_filters,
                applied_selections=resolved_filters.get("selections") or [],
            )
            logger.info(
                "Payload semantico preparado para webhook panel_id=%s semantic_top_keys=%s baseline_keys=%s scenario_names=%s",
                panel.id,
                sorted(list((semantic_snapshot or {}).keys())) if isinstance(semantic_snapshot, dict) else [],
                sorted(list(((semantic_snapshot or {}).get("baseline") or {}).keys()))[:20] if isinstance((semantic_snapshot or {}).get("baseline"), dict) else [],
                sorted(list(((semantic_snapshot or {}).get("scenarios") or {}).keys())) if isinstance((semantic_snapshot or {}).get("scenarios"), dict) else [],
            )

            logger.info(
                "Enviando notificacao para webhook",
                extra={
                    "panel_id": panel.id,
                    "panel_name": panel.name,
                },
            )

            try:
                sent = service.send_on_change(
                    {"id": panel.id, "name": panel.name, "file_name": panel.file_name, "hash": check_result.sha256},
                    check_result.diff,
                    payload=payload,
                    context=_build_context(check_result),
                )
            except Exception:
                # erro já logado no serviço
                continue

            if sent is not False:
                rule.last_sent_at = now
                repo.session.add(rule)
            else:
                logger.error(
                    "Webhook rejeitou notificacao; last_sent_at nao foi atualizado",
                    extra={"panel_id": panel.id, "panel_name": panel.name},
                )

        try:
            repo.session.commit()
        except Exception:
            repo.session.rollback()
            run_status = "error"
            raise

    except Exception as exc:
        run_status = "error"
        run_error = str(exc)
        raise
    finally:
        try:
            engine.close()
        except Exception:
            pass
        repo.close()
        finish_run(run_id, run_status, run_error)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format='{"timestamp": "%(asctime)s", "level": "%(levelname)s", '
        '"logger": "%(name)s", "message": "%(message)s"}',
    )

    load_settings.cache_clear()
    settings = load_settings()
    poll_interval_seconds = int(
        os.getenv("WATCH_INTERVAL_SECONDS")
        or os.getenv("POLL_INTERVAL")
        or settings.poll_interval
        or 60
    )

    logger.info(
        "Watcher iniciado (engine only). Intervalo=%ss, WEBHOOK_URL=%s",
        poll_interval_seconds,
        settings.webhook_url or "(not set)",
    )

    database_url = settings.database_url
    if not database_url:
        raise RuntimeError(
            "DATABASE_URL nao definido. Configure a string de conexao no ambiente."
        )

    init_engine(database_url)
    service = WebhookNotificationService(settings)

    while True:
        process_once(settings, service)
        time.sleep(poll_interval_seconds)


if __name__ == "__main__":
    main()
