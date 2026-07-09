from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from utils.database import SystemRun, get_session


def start_run(process_name: str, details: dict[str, Any] | None = None) -> int | None:
    try:
        session = get_session()
    except Exception:
        return None
    try:
        run = SystemRun(
            process_name=process_name,
            started_at=datetime.now(timezone.utc),
            status="running",
            details=details,
        )
        session.add(run)
        session.commit()
        return run.id
    except Exception:
        session.rollback()
        return None
    finally:
        session.close()


def finish_run(run_id: int | None, status: str, error: str | None = None, details: dict[str, Any] | None = None) -> None:
    if run_id is None:
        return
    try:
        session = get_session()
    except Exception:
        return
    try:
        run = session.get(SystemRun, run_id)
        if run is None:
            return
        run.finished_at = datetime.now(timezone.utc)
        run.status = status
        run.error = error
        if details is not None:
            run.details = details
        session.commit()
    except Exception:
        session.rollback()
    finally:
        session.close()
