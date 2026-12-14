"""Consumes campaign.message-events and completes runs (RUNNING -> COMPLETED).

Phase 2 (D-7): completion detection no longer runs a count(*) per message
event. Each event triggers at most one cheap EXISTS probe per run per
settings.completion_check_min_interval_seconds (throttled in memory); the
recovery loop (worker-retry-scheduler) additionally sweeps every RUNNING
run periodically, so a run whose final event was throttled still
completes. check_and_complete_run is an idempotent CAS.
"""

import time

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.logging import configure_logging, get_logger
from app.services.dispatch_service import check_and_complete_run
from app.workers.runtime import ReliableConsumer, install_signal_handlers

settings = get_settings()
configure_logging(settings.environment)
logger = get_logger(component="worker", worker_type="message-events")

TOPIC = "campaign.message-events"
GROUP_ID = "message-events-workers"

_TERMINAL_STATUSES = {"SENT", "DEAD", "FAILED_UNCONFIRMED", "SUPPRESSED", "CANCELLED"}
_last_check: dict[int, float] = {}


def should_check(run_id: int, now: float | None = None) -> bool:
    now = now or time.monotonic()
    last = _last_check.get(run_id, 0.0)
    if now - last < settings.completion_check_min_interval_seconds:
        return False
    _last_check[run_id] = now
    if len(_last_check) > 10_000:
        _last_check.clear()
    return True


def handle_event(event: dict, _msg=None) -> None:
    event_type = event.get("event_type")
    payload = event.get("payload", {})
    if event_type not in ("message.attempt_outcome", "message.batch_outcome"):
        return
    if payload.get("status") not in _TERMINAL_STATUSES:
        return
    run_id = int(payload["campaign_run_id"])
    if not should_check(run_id):
        return
    db = SessionLocal()
    try:
        if check_and_complete_run(db, run_id):
            logger.info("message_events.run_completed", campaign_run_id=run_id)
    except Exception:
        db.rollback()
        _last_check.pop(run_id, None)  # make the retry actually re-check
        raise
    finally:
        db.close()


def run() -> None:
    install_signal_handlers()
    ReliableConsumer(worker_type="message-events", topics=[TOPIC], group_id=GROUP_ID, handler=handle_event).run()


if __name__ == "__main__":
    run()
