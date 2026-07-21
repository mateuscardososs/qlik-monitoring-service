from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Protocol

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from configs.settings import Settings

logger = logging.getLogger("notification")


def _delivery_outcomes(response: httpx.Response) -> list[str] | None:
    """Return final provider outcomes, preserving compatibility with legacy webhooks."""
    try:
        body = response.json()
    except ValueError:
        return None
    deliveries = body.get("deliveries") if isinstance(body, dict) else None
    if not isinstance(deliveries, list):
        return None

    outcomes: list[str] = []
    for delivery in deliveries:
        results = delivery.get("results") if isinstance(delivery, dict) else None
        if not isinstance(results, dict):
            continue
        email_result = results.get("email")
        if isinstance(email_result, dict) and email_result.get("status"):
            outcomes.append(str(email_result["status"]).lower())
        whatsapp_result = (
            results.get("whatsapp_text_fallback")
            or results.get("whatsapp_template")
            or results.get("whatsapp")
        )
        if isinstance(whatsapp_result, dict) and whatsapp_result.get("status"):
            outcomes.append(str(whatsapp_result["status"]).lower())
    return outcomes


class NotificationService(Protocol):
    """Interface para serviços de notificação."""

    def send_on_change(self, panel: Dict[str, Any], diff: Dict[str, Any], *, payload: Dict[str, Any] | None = None, context: Dict[str, Any] | None = None) -> bool: ...

    def send_scheduled(self, panel: Dict[str, Any], rule: Dict[str, Any], *, payload: Dict[str, Any] | None = None, context: Dict[str, Any] | None = None) -> bool: ...

    def send_test(self, message: str) -> None: ...


def _http_timeout(settings: Settings) -> httpx.Timeout:
    return httpx.Timeout(settings.http_timeout)


@retry(
    stop=stop_after_attempt(5),
    wait=wait_exponential(multiplier=0.5, min=1, max=30),
    retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
)
def _post_with_retry(url: str, token: str, payload: Dict[str, Any], timeout: httpx.Timeout) -> httpx.Response:
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"}
    with httpx.Client(timeout=timeout) as client:
        response = client.post(url, json=payload, headers=headers)
        if response.status_code >= 500:
            response.raise_for_status()
        return response


class WebhookNotificationService:
    """Implementação que envia notificações para o webhook existente."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _notify_webhook(self, payload: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> bool:
        context = context or {}
        if not self.settings.webhook_url:
            logger.warning("Webhook nao configurado", extra=context)
            return False
        try:
            response = _post_with_retry(str(self.settings.webhook_url), self.settings.scanner_token, payload, _http_timeout(self.settings))
            if 200 <= response.status_code < 300:
                outcomes = _delivery_outcomes(response)
                if outcomes is not None and (
                    not outcomes or any(status not in {"ok", "deduplicated"} for status in outcomes)
                ):
                    logger.error(
                        "Webhook processou a requisicao, mas uma ou mais entregas falharam",
                        extra={**context, "delivery_outcomes": outcomes},
                    )
                    return False
                logger.info("Webhook notificado com sucesso", extra={**context, "status_code": response.status_code})
                return True
            else:
                error_context = {**context, "status_code": response.status_code, "webhook_response": response.text[:512]}
                logger.error("Webhook retornou erro HTTP (sem retentativa)", extra=error_context)
        except httpx.HTTPStatusError as exc:
            error_context = {**context, "status_code": exc.response.status_code, "webhook_response": exc.response.text[:512]}
            logger.error("Webhook retornou erro HTTP apos retentativas", extra=error_context)
        except httpx.TransportError as exc:
            logger.error("Falha de transporte ao chamar webhook apos retentativas: %s", exc, extra=context)
        except Exception as exc:  # pragma: no cover
            logger.error("Erro inesperado ao notificar webhook: %s", exc, extra=context, exc_info=True)
        return False

    def send_on_change(self, panel: Dict[str, Any], diff: Dict[str, Any], *, payload: Dict[str, Any] | None = None, context: Dict[str, Any] | None = None) -> bool:
        if payload is None:
            payload = {
                "panel": panel,
                "diff": diff,
                "triggered_at": datetime.now(timezone.utc).isoformat(),
            }
        return self._notify_webhook(payload, context)

    def send_scheduled(self, panel: Dict[str, Any], rule: Dict[str, Any], *, payload: Dict[str, Any] | None = None, context: Dict[str, Any] | None = None) -> bool:
        body = payload or {
            "panel": panel,
            "rule": rule,
            "triggered_at": datetime.now(timezone.utc).isoformat(),
        }
        return self._notify_webhook(body, context)

    def send_test(self, message: str) -> None:
        payload = {
            "message": message,
            "triggered_at": datetime.now(timezone.utc).isoformat(),
        }
        self._notify_webhook(payload, {"panel_id": "-", "file_name": "test", "hash_prefix": "-"})
