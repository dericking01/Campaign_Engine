"""Dispatch worker: consumes campaign.dispatch.<channel> and submits to Kannel.

Phase 2 design (D-1, D-3, §11):

* Batch consume (settings.dispatch_batch_size records), then one
  eligibility/status prefilter query per run in the batch.
  - not QUEUED, or run not RUNNING  -> no-op (resolved; e.g. already sent,
    paused, cancelled, or a duplicate command)
  - ineligible (DND / subscribed / cooldown) -> SUPPRESSED with reason,
    without consuming rate-limit capacity
  - eligible -> submitted concurrently (settings.dispatch_concurrency):
    rate-limit slot -> durable claim (committed) -> Kannel -> outcome
    transaction (see app.services.dispatch_service).
* Offsets: after the batch, each partition commits up to (not including)
  its lowest *unresolved* offset; partitions with unresolved records are
  rewound to it and retried after a backoff. A record is unresolved only
  if it failed before its claim (rate limiter/Redis down, DB down) - it is
  still QUEUED and nothing was sent. Once claimed, a record is resolved
  for offset purposes even if recording the outcome failed: the reaper
  turns that claim into FAILED_UNCONFIRMED; it is never re-sent.
* Fail closed: Redis unavailable -> no slot -> no claim -> no send.
* Stale subscriber projection -> the run is paused with a reason (never
  dispatches on unverifiable eligibility).
* Graceful shutdown: SIGTERM stops polling, lets in-flight submissions
  finish and record, commits, closes the consumer and HTTP pool.
"""

from __future__ import annotations

import json
import os
import socket
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from confluent_kafka import Consumer, KafkaException, TopicPartition

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.logging import configure_logging, get_logger
from app.gateways import kannel
from app.kafka.producer import close_producer
from app.observability import metrics
from app.services import campaign_hours
from app.services.settings_service import cached_flag
from app.redis.ratelimit import RateLimiterUnavailable, acquire_blocking, stale_slots_taken
from app.services import dispatch_service as ds
from app.services import eligibility_service as elig
from app.services import run_rates
from app.workers.runtime import (
    WATCHDOG_EXIT_CODE,
    Heartbeat,
    backoff_delay,
    install_signal_handlers,
    is_infrastructure_error,
    shutdown_requested,
    sleep_interruptible,
)

settings = get_settings()
configure_logging(settings.environment)

WORKER_TYPE = os.environ.get("WORKER_TYPE", "dispatch-sms")
CHANNEL = WORKER_TYPE.removeprefix("dispatch-").upper()
TOPIC = ds.dispatch_topic(CHANNEL)
GROUP_ID = f"dispatch-{CHANNEL.lower()}-workers"
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"

logger = get_logger(component="worker", worker_type=WORKER_TYPE)

OUTCOME_RECORD_ATTEMPTS = 6


@dataclass
class Record:
    msg: object
    command: dict
    resolved: bool = False


def parse_command(raw: bytes) -> dict | None:
    """Accepts a bare dispatch command (bulk publishing) or an outbox
    envelope {event_type: 'dispatch.command', payload: {...}} (retries and
    recovery republishes)."""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if isinstance(data, dict) and "payload" in data and "event_type" in data:
        data = data["payload"]
    if not isinstance(data, dict) or "message_id" not in data or "campaign_run_id" not in data:
        return None
    return data


def _record_outcome_with_retry(claim, cand, result) -> None:
    for attempt in range(1, OUTCOME_RECORD_ATTEMPTS + 1):
        db = SessionLocal()
        try:
            status = ds.record_outcome(
                db, claim=claim, channel=CHANNEL, result=result, cooldown_category=cand.cooldown_category,
                cooldown_days=cand.cooldown_days, is_staff=cand.is_staff,
            )
            if status:
                metrics.incr(f"dispatch:{CHANNEL}:status:{status}", rate=status == "SENT")
            metrics.incr(ds.GATEWAY_DETAIL_METRIC[result.detail])
            return
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            logger.error("dispatch.outcome_record_failed", message_id=claim.message_id, attempt=attempt,
                         error_type=type(exc).__name__)
            if attempt == OUTCOME_RECORD_ATTEMPTS:
                # Leave it SUBMITTING: the reaper resolves the expired claim to
                # FAILED_UNCONFIRMED (conservative - the gateway may have accepted it).
                metrics.incr("dispatch:outcome_record_abandoned")
                return
            time.sleep(backoff_delay(attempt, base=0.5, cap=8.0))
        finally:
            db.close()


def _release(claim) -> bool:
    db = SessionLocal()
    try:
        return ds.release_claim(db, claim)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.error("dispatch.release_claim_failed", message_id=claim.message_id, error_type=type(exc).__name__)
        return False
    finally:
        db.close()


def _frequency_ok(claim) -> bool:
    db = SessionLocal()
    try:
        return ds.verify_frequency(db, claim)
    except Exception as exc:  # noqa: BLE001 - fail closed
        logger.error("dispatch.frequency_recheck_failed", message_id=claim.message_id, error_type=type(exc).__name__)
        return False
    finally:
        db.rollback()
        db.close()


def submit_one(rec: Record, cand: elig.DispatchCandidate) -> None:
    """Runs in the worker pool. Sets rec.resolved once the record no longer
    needs redelivery. Raises on pre-claim infrastructure failure."""
    cmd = rec.command
    db = SessionLocal()
    try:
        claim = ds.claim_message(db, message_id=cand.message_id, campaign_run_id=cand.campaign_run_id,
                                 worker_id=WORKER_ID)
    finally:
        db.close()
    if claim is None:
        rec.resolved = True  # raced with pause/stop/another delivery - nothing to do
        return
    if not campaign_hours.is_open():
        _release(claim)  # unresolved: rewound, delivered again in the next permitted window
        return
    # The rate-limit slot is taken AFTER the claim commit and immediately
    # before the request, so the gateway sees the limiter's spacing (the
    # claim commit's variable latency no longer sits between slot and send).
    try:
        slot = acquire_blocking(CHANNEL, max_wait_seconds=settings.dispatch_ratelimit_max_wait_seconds,
                                max_lateness_seconds=(settings.dispatch_slot_max_lateness_ms / 1000.0)
                                if settings.dispatch_slot_max_lateness_ms > 0 else None)
    except RateLimiterUnavailable:
        _release(claim)
        raise  # fail closed: unresolved, retried once Redis is back
    metrics.incr(f"dispatch:{CHANNEL}:stale_slots_discarded", stale_slots_taken())
    if not slot:
        metrics.incr(f"dispatch:{CHANNEL}:ratelimit_timeouts")
        if not _release(claim):
            rec.resolved = True  # could not un-claim: the claim reaper resolves it conservatively
        return  # unresolved, back to QUEUED - retried
    # Mandatory campaign hours, re-checked after any rate-limiter wait and
    # immediately before the request: no gateway request starts at/after 18:30.
    if not campaign_hours.is_open():
        metrics.incr(f"dispatch:{CHANNEL}:held_outside_campaign_hours")
        if not _release(claim):
            rec.resolved = True  # could not un-claim: the claim reaper resolves it conservatively
        return
    # Global frequency cap, re-checked immediately before the request. Fail
    # closed: on any doubt the claim is released (unresolved -> redelivered),
    # and the next claim re-evaluates the cap authoritatively.
    if not _frequency_ok(claim):
        metrics.incr(f"dispatch:{CHANNEL}:frequency_recheck_held")
        if not _release(claim):
            rec.resolved = True
        return
    rec.resolved = True  # claimed and about to send: must never be re-sent from this record
    result = ds.submit_claimed(claim, text_body=cmd.get("text"), sender_id=cmd.get("sender_id") or "")
    metrics.incr(f"dispatch:{CHANNEL}:gateway_requests", rate=True)
    run_rates.record(cand.campaign_run_id, CHANNEL)
    _record_outcome_with_retry(claim, cand, result)


class DispatchWorker:
    def __init__(self):
        self.hb = Heartbeat(WORKER_TYPE)
        self.pool = ThreadPoolExecutor(max_workers=settings.dispatch_concurrency, thread_name_prefix="submit")
        self.consumer = Consumer(
            {
                "bootstrap.servers": settings.kafka_bootstrap_servers,
                "group.id": GROUP_ID,
                "auto.offset.reset": "earliest",
                "enable.auto.commit": False,
                "max.poll.interval.ms": 300_000,
                "session.timeout.ms": 45_000,
                "partition.assignment.strategy": "cooperative-sticky",
            }
        )
        self.failures = 0
        self.paused_runs: set[int] = set()
        from app.kafka.watchdog import ConsumerWatchdog
        self.watchdog = ConsumerWatchdog(self.consumer, WORKER_TYPE)
        self.exit_code = 0
        self.kill_paused = False

    # -- batch processing --------------------------------------------------
    def _handle_run(self, run_id: int, recs: list[Record]) -> list:
        """Prefilters one run's records; returns futures of submissions."""
        db = SessionLocal()
        try:
            cands = {c.message_id: c for c in elig.load_dispatch_candidates(
                db, run_id, [r.command["message_id"] for r in recs])}
            runnable = [c for c in cands.values() if c.status == "QUEUED" and c.run_status == "RUNNING"]
            if runnable:
                stale = elig.projection_freshness(db, list(runnable[0].product_exclusion_codes), cache_seconds=5)
                if stale:
                    ds.pause_run(db, run_id, actor_id=None, reason=f"auto-paused: {elig.ProjectionStale(stale)}"[:500])
                    logger.error("dispatch.run_auto_paused_projection_stale", campaign_run_id=run_id, stale=stale)
                    metrics.incr("eligibility:projection_stale_pauses")
                    for r in recs:
                        r.resolved = True  # QUEUED messages are republished on resume
                    return []
            to_suppress = [(c.message_id, c.reason) for c in runnable if c.reason]
            if to_suppress:
                n = ds.suppress_messages(db, run_id, to_suppress)
                db.commit()
                metrics.incr(f"dispatch:{CHANNEL}:suppressed", n)
        finally:
            db.close()

        futures = []
        for r in recs:
            c = cands.get(r.command["message_id"])
            if c is None or c.status != "QUEUED" or c.run_status != "RUNNING" or c.reason:
                r.resolved = True  # no-op, suppressed, or unknown message (cannot be dispatched)
                continue
            futures.append((r, self.pool.submit(submit_one, r, c)))
        return futures

    def process_batch(self, msgs: list) -> list[Record]:
        recs: list[Record] = []
        by_run: dict[int, list[Record]] = defaultdict(list)
        for m in msgs:
            cmd = parse_command(m.value())
            rec = Record(m, cmd or {})
            recs.append(rec)
            if cmd is None:
                logger.error("dispatch.malformed_command", topic=m.topic(), partition=m.partition(), offset=m.offset())
                metrics.incr(f"dispatch:{CHANNEL}:malformed_commands")
                rec.resolved = True  # poison: cannot be dispatched by anyone
                continue
            by_run[int(cmd["campaign_run_id"])].append(rec)

        futures = []
        for run_id, run_recs in by_run.items():
            try:
                futures.extend(self._handle_run(run_id, run_recs))
            except Exception as exc:  # noqa: BLE001 - prefilter failed: whole run group unresolved
                logger.error("dispatch.prefilter_failed", campaign_run_id=run_id, error_type=type(exc).__name__,
                             infrastructure=is_infrastructure_error(exc))
        for rec, fut in futures:
            try:
                fut.result()
            except RateLimiterUnavailable as exc:
                metrics.incr(f"dispatch:{CHANNEL}:ratelimiter_unavailable")
                logger.error("dispatch.fail_closed_ratelimiter", error=str(exc)[:200])
            except Exception as exc:  # noqa: BLE001
                logger.error("dispatch.submit_failed", error_type=type(exc).__name__, resolved=rec.resolved,
                             infrastructure=is_infrastructure_error(exc))
        return recs

    def commit_and_rewind(self, recs: list[Record]) -> bool:
        """Commits per partition up to the first unresolved record; rewinds
        partitions that have one. Returns True if anything is unresolved."""
        by_tp: dict[tuple[str, int], list[Record]] = defaultdict(list)
        for r in recs:
            by_tp[(r.msg.topic(), r.msg.partition())].append(r)
        commits, rewinds = [], []
        for (topic, part), rs in by_tp.items():
            rs.sort(key=lambda r: r.msg.offset())
            first_unresolved = next((r for r in rs if not r.resolved), None)
            if first_unresolved is None:
                commits.append(TopicPartition(topic, part, rs[-1].msg.offset() + 1))
            else:
                if first_unresolved.msg.offset() > rs[0].msg.offset():
                    commits.append(TopicPartition(topic, part, first_unresolved.msg.offset()))
                rewinds.append(TopicPartition(topic, part, first_unresolved.msg.offset()))
        if commits:
            try:
                self.consumer.commit(offsets=commits, asynchronous=False)
            except KafkaException as exc:
                logger.warning("dispatch.commit_failed", error=str(exc)[:200])
        for tp in rewinds:
            try:
                self.consumer.seek(tp)
            except KafkaException as exc:
                logger.warning("dispatch.seek_failed", error=str(exc)[:200])
        return bool(rewinds)

    def run(self) -> None:
        install_signal_handlers()
        self.consumer.subscribe([TOPIC])
        logger.info("dispatch_worker.start", topic=TOPIC, group=GROUP_ID, concurrency=settings.dispatch_concurrency,
                    batch=settings.dispatch_batch_size, worker_id=WORKER_ID)
        try:
            while not shutdown_requested():
                self.hb.beat()
                enabled = cached_flag(SessionLocal, "dispatch_enabled")
                hours_open = campaign_hours.is_open()
                if not enabled or not hours_open:
                    # Master dispatch kill switch, or outside the mandatory
                    # campaign hours: consume nothing, send nothing.
                    # Commands stay in Kafka; nothing is skipped.
                    if not self.kill_paused:
                        self.consumer.pause(self.consumer.assignment())
                        self.kill_paused = True
                        logger.warning("dispatch.kill_switch_off_paused" if not enabled
                                       else "dispatch.campaign_hours_closed_paused")
                    stray = self.consumer.poll(0.5)  # stays in the group
                    if stray is not None and not stray.error():
                        # A partition assigned after the pause (rebalance) delivered a
                        # record: rewind it and pause everything again - never skip.
                        self.consumer.seek(TopicPartition(stray.topic(), stray.partition(), stray.offset()))
                        self.consumer.pause(self.consumer.assignment())
                    self.watchdog.check(paused=True)
                    self.hb.beat(dispatch_enabled=enabled, campaign_hours_open=hours_open)
                    continue
                if self.kill_paused:
                    self.consumer.resume(self.consumer.assignment())
                    self.kill_paused = False
                    self.hb.beat(force=True, dispatch_enabled=True, campaign_hours_open=True)
                    logger.info("dispatch.dispatch_resumed")
                reason = self.watchdog.check()
                if reason:
                    self.exit_code = WATCHDOG_EXIT_CODE  # restart with a fresh Kafka client
                    break
                msgs = self.consumer.consume(num_messages=settings.dispatch_batch_size, timeout=1.0)
                msgs = [m for m in msgs if not m.error()] if msgs else []
                if not msgs:
                    continue
                self.watchdog.progressed()
                recs = self.process_batch(msgs)
                unresolved = self.commit_and_rewind(recs)
                if unresolved:
                    self.failures += 1
                    delay = backoff_delay(self.failures, base=0.5, cap=15.0)
                    metrics.incr(f"dispatch:{CHANNEL}:batch_retries")
                    logger.warning("dispatch.batch_unresolved", unresolved=sum(not r.resolved for r in recs),
                                   retry_in_s=round(delay, 2))
                    # Pause everything while backing off: poll() keeps us in the group
                    # but must not hand us (and thereby skip) any record.
                    assigned = self.consumer.assignment()
                    self.consumer.pause(assigned)
                    try:
                        end = time.time() + delay
                        while time.time() < end and not shutdown_requested():
                            self.hb.beat()
                            stray = self.consumer.poll(0)
                            if stray is not None and not stray.error():
                                self.consumer.seek(TopicPartition(stray.topic(), stray.partition(), stray.offset()))
                            sleep_interruptible(min(0.5, end - time.time()))
                    finally:
                        try:
                            self.consumer.resume(self.consumer.assignment())
                        except KafkaException:
                            pass
                else:
                    self.failures = 0
        finally:
            self.pool.shutdown(wait=True)
            try:
                self.consumer.close()
            except Exception:  # noqa: BLE001
                pass
            kannel.close_client()
            close_producer()
            logger.info("dispatch_worker.stopped")
        if self.exit_code:
            raise SystemExit(self.exit_code)


def run() -> None:
    DispatchWorker().run()


if __name__ == "__main__":
    run()
