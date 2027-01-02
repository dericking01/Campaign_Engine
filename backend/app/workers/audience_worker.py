"""Consumes campaign.audience.events 'audience.generate_requested' and runs
audience generation (rotation + eligibility) out-of-process from the API.

Phase 2: ReliableConsumer (commit after success; bounded retries + DLQ;
infrastructure outages and "generation already in progress elsewhere"
retried with backoff). Generation itself is idempotent per zone - see
app.services.campaign_service.generate_audience / app.rotation.engine.
"""

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.logging import configure_logging, get_logger
from app.services.campaign_service import generate_audience
from app.workers.runtime import ConcurrentConsumer, install_signal_handlers

settings = get_settings()
configure_logging(settings.environment)
logger = get_logger(component="worker", worker_type="audience")

TOPIC = "campaign.audience.events"
GROUP_ID = "audience-workers"


def handle_event(event: dict, _msg=None) -> None:
    if event.get("event_type") != "audience.generate_requested":
        return
    db = SessionLocal()
    try:
        generate_audience(db, int(event["payload"]["campaign_run_id"]))
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def run() -> None:
    install_signal_handlers()
    # Up to two runs at once per replica (three replicas): a run whose event
    # lands on a busy worker's partition no longer waits for that worker's run.
    ConcurrentConsumer(worker_type="audience", topics=[TOPIC], group_id=GROUP_ID, handler=handle_event,
                       concurrency=settings.run_worker_concurrency, max_poll_interval_ms=3_600_000).run()


if __name__ == "__main__":
    run()
