"""Retry scheduler + recovery loop (Phase 2 §6) - see app.services.recovery_service.

Every POLL_INTERVAL_SECONDS: requeue due RETRYING messages (via the outbox).
Every settings.recovery_interval_seconds: expire stale SUBMITTING claims,
republish stranded QUEUED messages, complete/finalise runs, record gauges.

Stranded-vs-backlog: a QUEUED message is normal backlog while its dispatch
command is still waiting in Kafka. The DispatchWatermark below snapshots
each dispatch topic's end offsets over time; once the dispatch consumer
group's committed offsets have passed a snapshot taken at time t, every
command published before t has been consumed - so a message that has been
QUEUED since before t (and longer than the stranded threshold) lost its
command. This works during multi-hour backlogs, not only when lag is zero.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

from confluent_kafka import Consumer, TopicPartition

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.logging import configure_logging, get_logger
from app.kafka.producer import close_producer
from app.observability import metrics
from app.services import frequency_service as freq
from app.services import recovery_service as rec
from app.workers.runtime import Heartbeat, backoff_delay, install_signal_handlers, shutdown_requested, \
    sleep_interruptible

settings = get_settings()
configure_logging(settings.environment)
logger = get_logger(component="worker", worker_type="retry-scheduler")

POLL_INTERVAL_SECONDS = 2.0
CHANNELS = ("SMS", "IVR", "DOCTOR")


class DispatchWatermark:
    """Per channel: periodic snapshots of the dispatch topic's high offsets,
    and the latest snapshot time whose offsets the dispatch group has
    committed past ("every command published before t was consumed").

    Survives broker loss: a channel whose metadata/offset calls fail gets a
    fresh client on the next tick, and snapshots are dropped when the topic
    was evidently recreated (offsets went backwards or partitions changed) -
    otherwise old high offsets would never be reached again and stranded
    commands would never be republished (found by the staging Kafka
    volume-loss fault test)."""

    def __init__(self):
        self.snapshots: dict[str, list[tuple[datetime, dict[int, int]]]] = {c: [] for c in CHANNELS}
        self.admin: dict[str, Consumer | None] = {c: None for c in CHANNELS}

    @staticmethod
    def _client(c: str) -> Consumer:
        return Consumer({
            "bootstrap.servers": settings.kafka_bootstrap_servers,
            "group.id": f"dispatch-{c.lower()}-workers",  # read-only: never subscribes or commits
            "enable.auto.commit": False,
        })

    def _reset(self, c: str) -> None:
        old, self.admin[c] = self.admin[c], None
        self.snapshots[c] = []
        if old is not None:
            try:
                old.close()
            except Exception:  # noqa: BLE001 - client already broken
                pass

    def _partitions(self, consumer, topic) -> list[int]:
        md = consumer.list_topics(topic, timeout=10)
        return sorted(md.topics[topic].partitions) if topic in md.topics else []

    def _tick_channel(self, c: str, now: datetime) -> datetime | None:
        if self.admin[c] is None:
            self.admin[c] = self._client(c)
        consumer = self.admin[c]
        topic = f"campaign.dispatch.{c.lower()}"
        parts = self._partitions(consumer, topic)
        if not parts:
            return None
        highs = {p: consumer.get_watermark_offsets(TopicPartition(topic, p), timeout=10)[1] for p in parts}
        committed = {tp.partition: tp.offset for tp in consumer.committed(
            [TopicPartition(topic, p) for p in parts], timeout=10)}
        lag = sum(max(0, highs[p] - max(committed.get(p, 0), 0)) for p in parts)
        metrics.gauge(f"kafka:lag:dispatch-{c.lower()}", lag)
        snaps = self.snapshots[c]
        if snaps and (set(snaps[-1][1]) != set(highs)
                      or any(highs[p] < off for p, off in snaps[-1][1].items() if p in highs)):
            logger.warning("watermark.topic_reset_detected", channel=c)
            metrics.incr("recovery:watermark_resets")
            snaps = []
        snaps.append((now, highs))
        consumed_through = None
        keep_from = 0
        for i, (t, h) in enumerate(snaps):
            if all(committed.get(p, -1) >= off or off == 0 for p, off in h.items()):
                consumed_through = t
                keep_from = i
        self.snapshots[c] = snaps[keep_from:][-500:]
        return consumed_through

    def tick(self) -> dict[str, datetime]:
        """Takes a snapshot per channel; returns {channel: t} for channels
        where a consumed-through time is known. A failing channel is skipped
        (no stranded republish for it this pass) and reconnected next tick."""
        out: dict[str, datetime] = {}
        now = datetime.now(timezone.utc)
        for c in CHANNELS:
            try:
                t = self._tick_channel(c, now)
            except Exception as exc:  # noqa: BLE001 - broker trouble must not stop recovery
                logger.warning("watermark.channel_failed", channel=c, error_type=type(exc).__name__)
                metrics.incr("recovery:watermark_failures")
                self._reset(c)
                continue
            if t is not None:
                out[c] = t
        return out


def run() -> None:
    install_signal_handlers()
    hb = Heartbeat("retry-scheduler")
    watermark = DispatchWatermark()
    next_recovery = 0.0
    next_prune = time.time() + 300
    failures = 0
    logger.info("retry_scheduler.start", recovery_interval_s=settings.recovery_interval_seconds,
                claim_expiry_s=settings.dispatch_claim_expiry_seconds,
                stranded_threshold_s=settings.stranded_queued_threshold_seconds)
    try:
        while not shutdown_requested():
            hb.beat()
            db = SessionLocal()
            try:
                moved = rec.retry_due_messages(db)
                if time.time() >= next_recovery:
                    started = time.monotonic()
                    expired = rec.expire_stale_claims(db)
                    consumed = watermark.tick()
                    stranded = rec.republish_stranded(db, consumed_before=consumed) if consumed else 0
                    swept = rec.sweep_runs(db)
                    gauges = rec.backlog_gauges(db)
                    metrics.observe("recovery:pass", time.monotonic() - started)
                    hb.beat(force=True, last_recovery_ts=int(time.time()), **gauges)
                    if expired or stranded or swept["completed"] or swept["finalized"]:
                        logger.info("recovery.pass", expired=expired, stranded=stranded, **swept)
                    next_recovery = time.time() + settings.recovery_interval_seconds
                if time.time() >= next_prune:
                    # Frequency ledger rows long past the 168 h window (bounded batch).
                    pruned = freq.prune(db)
                    if pruned:
                        logger.info("frequency.ledger_pruned", rows=pruned)
                    next_prune = time.time() + (60 if pruned else 3600)
                failures = 0
                sleep_interruptible(0.2 if moved else POLL_INTERVAL_SECONDS)
            except Exception as exc:  # noqa: BLE001 - keep the loop alive; back off
                failures += 1
                db.rollback()
                logger.exception("retry_scheduler.pass_failed", error_type=type(exc).__name__)
                sleep_interruptible(backoff_delay(failures))
            finally:
                db.close()
    finally:
        close_producer()
        logger.info("retry_scheduler.stopped")


if __name__ == "__main__":
    run()
