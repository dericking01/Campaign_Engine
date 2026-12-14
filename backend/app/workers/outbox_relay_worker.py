"""Tails campaign.events for unpublished rows and publishes them to Kafka -
the other half of the transactional outbox pattern (writers are
app.services.outbox.write_event, in the same DB transaction as the
business state change). See docs/architecture.md.

Phase 2 (D-5): a row is marked published only after the broker
acknowledged that exact record (delivery report). Rows whose delivery
failed - or were still unreported when flush timed out - stay unpublished
and are retried on a later pass, so a partial batch never loses events.
Consumers are idempotent, so the rare "acked but the published_at UPDATE
then failed" case only causes a harmless redelivery.

Ordering caveat: if record N fails and N+1 succeeds, N is published on a
later pass (after N+1). Every consumer here is idempotent and
state-machine guarded, so this is tolerated - see docs/architecture.md.

Uses SELECT ... FOR UPDATE SKIP LOCKED so several relay replicas could run
without double-publishing (only one runs today).
"""

import time

from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.logging import configure_logging, get_logger
from app.kafka.producer import close_producer, produce_batch
from app.observability import metrics
from app.workers.runtime import Heartbeat, backoff_delay, is_infrastructure_error, shutdown_requested, install_signal_handlers

settings = get_settings()
configure_logging(settings.environment)
logger = get_logger(component="worker", worker_type="outbox-relay")

BATCH_SIZE = 1000
IDLE_SLEEP_SECONDS = 0.5


def relay_one_batch(db) -> tuple[int, int]:
    """Returns (published, failed) for one batch."""
    rows = db.execute(
        text("""
            SELECT id, created_at, kafka_topic, kafka_key, payload, event_type, aggregate_type, aggregate_id
            FROM campaign.events
            WHERE published_at IS NULL
            ORDER BY id
            LIMIT :limit
            FOR UPDATE SKIP LOCKED
        """),
        {"limit": BATCH_SIZE},
    ).mappings().all()
    if not rows:
        db.commit()
        return 0, 0

    records = [
        (
            row["kafka_topic"],
            row["kafka_key"],
            {
                "event_id": row["id"],
                "event_type": row["event_type"],
                "aggregate_type": row["aggregate_type"],
                "aggregate_id": row["aggregate_id"],
                "payload": row["payload"],
            },
        )
        for row in rows
    ]
    res = produce_batch(records)
    acked = sorted(res.acked)
    if acked:
        db.execute(
            text("""
                UPDATE campaign.events e SET published_at = now()
                FROM unnest(CAST(:ids AS bigint[]), CAST(:created AS timestamptz[])) AS k(id, created_at)
                WHERE e.id = k.id AND e.created_at = k.created_at AND e.published_at IS NULL
            """),
            {"ids": [rows[i]["id"] for i in acked], "created": [rows[i]["created_at"] for i in acked]},
        )
    db.commit()
    if res.failed:
        logger.warning("outbox_relay.partial_batch", published=len(acked), failed=len(res.failed))
    metrics.incr("outbox:published", len(acked))
    if res.failed:
        metrics.incr("outbox:publish_failed", len(res.failed))
    return len(acked), len(res.failed)


def oldest_unpublished_age_seconds(db) -> float:
    age = db.execute(
        text("""
            SELECT EXTRACT(EPOCH FROM now() - min(created_at)) FROM campaign.events
            WHERE published_at IS NULL
        """)
    ).scalar()
    return float(age or 0.0)


def run() -> None:
    install_signal_handlers()
    hb = Heartbeat("outbox-relay")
    logger.info("outbox_relay.start")
    failures = 0
    last_lag_probe = 0.0
    try:
        while not shutdown_requested():
            hb.beat()
            db = SessionLocal()
            try:
                published, failed = relay_one_batch(db)
                if time.time() - last_lag_probe > 10:
                    metrics.gauge("outbox:oldest_unpublished_age_s", oldest_unpublished_age_seconds(db))
                    last_lag_probe = time.time()
                failures = failures + 1 if failed and not published else 0
                if published:
                    logger.info("outbox_relay.published", count=published)
                if failed and not published:
                    time.sleep(backoff_delay(failures))
                elif published < BATCH_SIZE:
                    time.sleep(IDLE_SLEEP_SECONDS)
            except Exception as exc:
                failures += 1
                db.rollback()
                logger.exception("outbox_relay.batch_failed", infrastructure=is_infrastructure_error(exc))
                time.sleep(backoff_delay(failures))
            finally:
                db.close()
    finally:
        close_producer()
        logger.info("outbox_relay.stopped")


if __name__ == "__main__":
    run()
