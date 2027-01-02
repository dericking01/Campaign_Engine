"""Shared worker entrypoint: dispatches to the real per-worker-type module
where one now exists (ingestion, outbox-relay as of Phase 2; audience as of
Phase 4; scheduler/dispatch-*/retry-scheduler as of Phase 5;
message-events/analytics as of Phase 7), and falls back to a
heartbeat-only stub loop for worker types not yet implemented (rotation -
see the note below for why that one stays a stub on purpose). Proves each
container starts cleanly, can reach Postgres, and heartbeats into Redis -
see docs/architecture.md "Docker / Networking" health-check design.
"""

import os
import sys
import time

import redis
from sqlalchemy import text

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger

settings = get_settings()
configure_logging(settings.environment)

WORKER_TYPE = os.environ.get("WORKER_TYPE", "unknown")
logger = get_logger(component="worker", worker_type=WORKER_TYPE)

_REAL_WORKER_ENTRYPOINTS = {
    "ingestion": "app.workers.ingestion_worker",
    "outbox-relay": "app.workers.outbox_relay_worker",
    # Rotation is folded into the audience worker rather than split into a
    # separate process: selecting a zone's slice and advancing its
    # rotation_state cursor are one atomic transaction (see
    # app.rotation.engine), so a standalone "rotation worker" would need
    # complex cross-process coordination for what is fundamentally a single
    # step. worker-rotation stays a stub for now - a candidate future role
    # is scheduling *which* runs are due, not performing rotation itself.
    "audience": "app.workers.audience_worker",
    # Materializes + publishes a run's dispatch commands on
    # 'run.start_requested' (app.services.dispatch_service.queue_run_messages) -
    # see docs/architecture.md Phase 5.
    "scheduler": "app.workers.scheduler_worker",
    # One process per channel; app.workers.dispatch_worker derives which
    # channel/topic from WORKER_TYPE's "dispatch-" suffix.
    "dispatch-sms": "app.workers.dispatch_worker",
    "dispatch-ivr": "app.workers.dispatch_worker",
    "dispatch-doctor": "app.workers.dispatch_worker",
    "retry-scheduler": "app.workers.retry_scheduler_worker",
    # Releases running runs' dispatch commands in small fair windows - see
    # app.services.dispatch_feed.
    "dispatch-feeder": "app.workers.dispatch_feeder_worker",
    # Detects run completion (RUNNING -> COMPLETED) and triggers the
    # analytics rollup - see app.workers.message_events_worker.
    "message-events": "app.workers.message_events_worker",
    # Computes + caches each completed run's analytics rollup - see
    # app.workers.analytics_worker / app.analytics.rollup.
    "analytics": "app.workers.analytics_worker",
}


_next = {"tick": 0.0, "sync": 0.0, "alerts": 0.0}


def _automation_step(engine) -> None:
    """worker-rotation also hosts the autonomous scheduler tick
    (app.services.automation_service) and the periodic subscriber
    projection refresh and the alert evaluator. All are idempotent and
    lock-protected."""
    now = time.time()
    if now >= _next["tick"]:
        _next["tick"] = now + settings.automation_tick_seconds
        try:
            from app.services.automation_service import run_tick

            run_tick(engine)
        except Exception:
            logger.exception("automation.tick_crashed")
    if settings.subscription_sync_interval_minutes > 0 and now >= _next["sync"]:
        _next["sync"] = now + settings.subscription_sync_interval_minutes * 60
        try:
            from app.services.subscription_service import sync_all

            sync_all(engine)
        except Exception:
            logger.exception("subscription.periodic_sync_crashed")
    if now >= _next["alerts"]:
        _next["alerts"] = now + settings.alert_evaluate_seconds
        try:
            from app.services.alert_service import run_evaluation

            run_evaluation(engine)
        except Exception:
            logger.exception("alerts.evaluation_crashed")


def main() -> None:
    if WORKER_TYPE in _REAL_WORKER_ENTRYPOINTS:
        import importlib

        module = importlib.import_module(_REAL_WORKER_ENTRYPOINTS[WORKER_TYPE])
        module.run()
        return

    logger.info("worker.stub_start")

    from app.core.db import engine

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        logger.info("worker.postgres_check", status="ok")
    except Exception:
        logger.exception("worker.postgres_check_failed")
        sys.exit(1)

    r = redis.Redis(host=settings.redis_host, port=settings.redis_port, db=settings.redis_db)
    from app.workers.runtime import Heartbeat

    hb = Heartbeat(WORKER_TYPE, every=0)

    # worker-rotation hosts the (idempotent, campaign-schema-only) RANGE
    # partition maintenance - see app.maintenance.partitions. Runs at start
    # and then every PARTITION_MAINTENANCE_INTERVAL_SECONDS; a failure is
    # logged at error level, recorded in Redis (maintenance:partitions) and
    # surfaces as an unhealthy container via the --check healthcheck.
    maintenance_enabled = WORKER_TYPE == "rotation" and os.environ.get(
        "PARTITION_MAINTENANCE_ENABLED", "true"
    ).lower() == "true"
    maintenance_interval = int(os.environ.get("PARTITION_MAINTENANCE_INTERVAL_SECONDS", "21600"))
    next_maintenance = 0.0

    while True:
        hb.beat()
        logger.debug("worker.heartbeat")
        if WORKER_TYPE == "rotation":
            _automation_step(engine)
        if maintenance_enabled and time.time() >= next_maintenance:
            try:
                from app.maintenance.partitions import run_and_log

                run_and_log(engine, r)
            except Exception:
                logger.exception("partitions.maintenance_crashed")
            try:  # disabled until the retention policy is approved: dry-run report only
                from app.maintenance import retention

                retention.run(engine)
            except Exception:
                logger.exception("retention.crashed")
            next_maintenance = time.time() + maintenance_interval
        time.sleep(5)


if __name__ == "__main__":
    main()
