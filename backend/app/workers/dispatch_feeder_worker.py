"""Dispatch feeder: keeps every running run's dispatch commands flowing in
small, fair windows (see app.services.dispatch_feed).

One active feeder at a time: it holds a PostgreSQL session advisory lock
on a dedicated connection, so a second replica (or an overlapping
restart) waits as a standby and takes over within seconds when the lock
holder's connection goes away. Each pass is short (one count and at most
one bounded select per run and channel); failures back off and retry.
"""

from __future__ import annotations

import time

from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import SessionLocal, engine
from app.core.logging import configure_logging, get_logger
from app.kafka.producer import close_producer
from app.services import campaign_hours
from app.services import dispatch_feed as feed
from app.services.settings_service import cached_flag
from app.workers.runtime import Heartbeat, backoff_delay, install_signal_handlers, shutdown_requested, \
    sleep_interruptible

settings = get_settings()
configure_logging(settings.environment)
logger = get_logger(component="worker", worker_type="dispatch-feeder")

PASS_INTERVAL_SECONDS = 1.0
LOCK_KEY = 0x63655F66656564  # "ce_feed"


def _hold_leader_lock(conn) -> bool:
    return bool(conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}).scalar())


def run() -> None:
    install_signal_handlers()
    hb = Heartbeat("dispatch-feeder")
    failures = 0
    lock_conn = None
    logger.info("dispatch_feeder.start", lookahead_s=feed.LOOKAHEAD_SECONDS)
    try:
        while not shutdown_requested():
            try:
                if lock_conn is None:
                    lock_conn = engine.connect()
                    lock_conn.execute(text("SET application_name = 'campaign-dispatch-feeder'"))
                    lock_conn.commit()
                    if not _hold_leader_lock(lock_conn):
                        lock_conn.rollback()
                        lock_conn.close()
                        lock_conn = None
                        hb.beat(force=True, state="standby")
                        sleep_interruptible(5)
                        continue
                    lock_conn.commit()
                    logger.info("dispatch_feeder.leader")
                else:
                    lock_conn.execute(text("SELECT 1")).scalar()  # lock connection still alive
                    lock_conn.rollback()
                started = time.monotonic()
                open_ = cached_flag(SessionLocal, "dispatch_enabled") and campaign_hours.is_open()
                db = SessionLocal()
                try:
                    state = feed.feed_once(db, sending_open=open_)
                finally:
                    db.close()
                failures = 0
                hb.beat(state="feeding" if open_ else "idle_closed", pass_ms=round(1000 * (time.monotonic() - started)),
                        runs=sum(len(c["runs"]) for c in state["channels"].values()))
                sleep_interruptible(max(0.1, PASS_INTERVAL_SECONDS - (time.monotonic() - started)))
            except Exception as exc:  # noqa: BLE001 - keep feeding; back off
                failures += 1
                logger.exception("dispatch_feeder.pass_failed", error_type=type(exc).__name__)
                if lock_conn is not None:
                    try:
                        lock_conn.close()  # re-acquire: the lock may have gone with the connection
                    except Exception:  # noqa: BLE001
                        pass
                    lock_conn = None
                hb.beat(force=True, state="backoff", failures=failures)
                sleep_interruptible(backoff_delay(failures, cap=15.0))
    finally:
        if lock_conn is not None:
            try:
                lock_conn.close()
            except Exception:  # noqa: BLE001
                pass
        close_producer()
        logger.info("dispatch_feeder.stopped")


if __name__ == "__main__":
    run()
