"""Consumes campaign.analytics.events ('run.completed') and materialises the
run's analytics rollup (app.analytics.rollup.compute_and_store_rollup - an
upsert, so redelivery is idempotent).

Phase 2 (D-10): the previous loop retried a failing record forever every
2 s, so one poison event blocked analytics for every later run. Now:
bounded retries with exponential backoff, then the record is copied to
campaign.analytics.events.dlq (with error metadata) and skipped; database
outages are still retried indefinitely. Dead-lettered rollups can be
replayed by an admin: POST /api/v1/analytics/runs/{id}/recompute.
"""

import threading
import time

from app.analytics import intelligence_refresh
from app.analytics.rollup import compute_and_store_rollup
from app.core.config import get_settings
from app.core.db import SessionLocal, engine
from app.core.logging import configure_logging, get_logger
from app.workers.runtime import ReliableConsumer, install_signal_handlers, shutdown_requested, sleep_interruptible

settings = get_settings()
configure_logging(settings.environment)
logger = get_logger(component="worker", worker_type="analytics")

TOPIC = "campaign.analytics.events"
GROUP_ID = "analytics-workers"


def handle_event(event: dict, _msg=None) -> None:
    if event.get("event_type") not in ("run.completed", "analytics.recompute_requested"):
        return
    db = SessionLocal()
    try:
        compute_and_store_rollup(db, int(event["payload"]["campaign_run_id"]))
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


REFRESH_INTERVAL_S = 300


def _refresh_loop() -> None:
    """Campaign Intelligence projections: incremental, bounded, every 5 min
    (one instance at a time via advisory lock). Failures are recorded per
    source in analytics_watermarks and alerted on when they persist."""
    sleep_interruptible(20)
    while not shutdown_requested():
        started = time.monotonic()
        try:
            out = intelligence_refresh.refresh(engine)
            logger.info("analytics.refresh", seconds=round(time.monotonic() - started, 1), **out)
        except Exception as exc:  # noqa: BLE001 - loop must survive (DB outage etc.)
            logger.warning("analytics.refresh_failed", error_type=type(exc).__name__)
        sleep_interruptible(REFRESH_INTERVAL_S)


def run() -> None:
    install_signal_handlers()
    threading.Thread(target=_refresh_loop, name="intelligence-refresh", daemon=True).start()
    # The chat-engagement query reads a large external table; bounded but generous.
    ReliableConsumer(worker_type="analytics", topics=[TOPIC], group_id=GROUP_ID, handler=handle_event,
                     max_attempts=4, max_poll_interval_ms=900_000).run()


if __name__ == "__main__":
    run()
