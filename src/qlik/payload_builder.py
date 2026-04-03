from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from qlik.qlik_client import CheckResult


def build_webhook_payload(
    result: CheckResult,
    authorized_contacts: Iterable[Dict[str, Optional[str]]],
    semantic_snapshot: Optional[Dict[str, Any]] = None,
    semantic_diff: Optional[List[str]] = None,
    instrucoes: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Constrói o payload esperado por api.webhook.WebhookPayload.
    """
    return {
        "panel": {
            "id": result.panel_id,
            "name": result.panel_name,
            "file_name": result.file_name or result.panel_name,
            "hash": result.sha256,
        },
        "triggered_at": datetime.now(timezone.utc).isoformat(),
        "hash": result.sha256,
        "sha256": result.sha256,
        "previous_snapshot": result.previous_snapshot,
        "current_snapshot": result.current_snapshot,
        "diff": result.diff,
        "semantic_snapshot": semantic_snapshot,
        "semantic_diff": semantic_diff or [],
        "authorized_contacts": list(authorized_contacts),
        "instrucoes": instrucoes
        or "Gerar texto breve e executivo com mudanças (de / para) e percentuais.",
    }
