"""Consumes campaign.audience.events 'run.start_requested' and materialises +
publishes the run's dispatch commands (app.services.dispatch_service.
queue_run_messages - idempotent, safe to redeliver).

Phase 2: runs on ReliableConsumer - commit only after success, bounded
retries + DLQ for poison records, indefinite backoff for infrastructure
outages (a failed bulk publish raises PublishError and is retried).
"""

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.logging import configure_logging, get_logger
from app.services.dispatch_service import queue_run_messages
from app.workers.runtime import ConcurrentConsumer, install_signal_handlers

settings = get_settings()
configure_logging(settings.environment)
logger = get_logger(component="worker", worker_type="scheduler")

TOPIC = "campaign.audience.events"
GROUP_ID = "scheduler-workers"


def handle_event(event: dict, _msg=None) -> None:
    if event.get("event_type") != "run.start_requested":
        return
    db = SessionLocal()
    try:
        queue_run_messages(db, int(event["payload"]["campaign_run_id"]))
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def run() -> None:
    install_signal_handlers()
    # Materialising + publishing millions of commands can take a while.
    # Up to two runs at once per replica (three replicas): a run whose event
    # lands on a busy worker's partition no longer waits for that worker's run.
    ConcurrentConsumer(worker_type="scheduler", topics=[TOPIC], group_id=GROUP_ID, handler=handle_event,
                       concurrency=settings.run_worker_concurrency, max_poll_interval_ms=3_600_000).run()


if __name__ == "__main__":
    run()
