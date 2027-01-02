"""Shared worker runtime (Phase 2): graceful shutdown, heartbeats, error
classification and a reliable Kafka consumer loop.

ReliableConsumer fixes D-3/D-10 for every consumer:

* an offset is committed only after its record was durably processed (or
  deliberately dead-lettered) - a later success never commits past an
  earlier unresolved record, because records are processed strictly in
  order per partition and a failing record blocks its partition (not the
  whole consumer) until it is resolved;
* infrastructure failures (DB/Redis/Kafka down) are retried indefinitely
  with capped exponential backoff - an outage must not dead-letter good
  work;
* any other failure is retried a bounded number of times, then the record
  is copied to the topic's DLQ (with error metadata) and skipped, so one
  poison pill can no longer block a partition forever;
* while backing off, the consumer keeps calling poll() on paused
  partitions so it stays in the group (max.poll.interval.ms), and a
  rebalance that revokes the partition abandons the retry (the new owner
  re-processes from the last committed offset).
"""

from __future__ import annotations

import json
import os
import random
import signal
import socket
import threading
import time
from collections.abc import Callable

from confluent_kafka import Consumer, KafkaException, TopicPartition

from app.core.config import get_settings
from app.core.logging import get_logger
from app.kafka.producer import PublishError, publish
from app.observability import metrics
from app.redis.client import get_redis

settings = get_settings()
logger = get_logger(component="worker_runtime")

_shutdown = threading.Event()


WATCHDOG_EXIT_CODE = 75  # EX_TEMPFAIL: restart me (see app.kafka.watchdog)


def install_signal_handlers() -> None:
    def _handler(signum, _frame):
        logger.info("worker.shutdown_requested", signal=signum)
        _shutdown.set()

    signal.signal(signal.SIGTERM, _handler)
    signal.signal(signal.SIGINT, _handler)


def shutdown_requested() -> bool:
    return _shutdown.is_set()


def request_shutdown() -> None:
    _shutdown.set()


def sleep_interruptible(seconds: float) -> None:
    _shutdown.wait(max(0.0, seconds))


def backoff_delay(attempt: int, *, base: float = 1.0, cap: float = 30.0) -> float:
    """Capped exponential backoff with +-20% jitter; attempt starts at 1."""
    d = min(cap, base * (2 ** max(0, attempt - 1)))
    return d * random.uniform(0.8, 1.2)


def is_infrastructure_error(exc: BaseException) -> bool:
    """True for failures of a dependency (DB/Redis/Kafka) rather than of the
    record being processed - those are retried indefinitely, never DLQ'd."""
    import redis as _redis
    from sqlalchemy.exc import DBAPIError, OperationalError, InterfaceError, TimeoutError as SATimeout

    from app.redis.locks import LockNotAcquired
    from app.redis.ratelimit import RateLimiterUnavailable

    if isinstance(exc, (OperationalError, InterfaceError, SATimeout, _redis.RedisError, KafkaException,
                        PublishError, RateLimiterUnavailable, LockNotAcquired, ConnectionError, TimeoutError)):
        return True
    if isinstance(exc, DBAPIError) and exc.connection_invalidated:
        return True
    return False


class Heartbeat:
    """worker:heartbeat:<type>:<host> = JSON {ts, ...} with a 60s TTL, written
    at most every ``every`` seconds. Read by app.scripts.worker_health
    (container healthchecks) and the /system/metrics endpoint."""

    def __init__(self, worker_type: str, every: float = 10.0):
        self.worker_type = worker_type
        self.host = socket.gethostname()
        self.every = every
        self._last = 0.0
        self.extra: dict = {}

    @property
    def key(self) -> str:
        return f"worker:heartbeat:{self.worker_type}:{self.host}"

    def beat(self, force: bool = False, **extra) -> None:
        self.extra.update(extra)
        if not force and time.time() - self._last < self.every:
            return
        self._last = time.time()
        try:
            get_redis().set(self.key, json.dumps({"ts": int(time.time()), "pid": os.getpid(), **self.extra}), ex=60)
        except Exception:  # noqa: BLE001 - a missed beat is visible to the healthcheck
            logger.warning("worker.heartbeat_failed", worker_type=self.worker_type)


    def busy(self, **info):
        """Context manager for one unit of work that may block for minutes
        (a run's audience build or initialisation is a few long SQL
        statements). A daemon thread keeps beating with state=busy, when
        the work began and what it is, so a busy worker is never taken for
        a frozen one; state returns to idle afterwards. A worker whose busy
        period outlives every statement timeout is stalled - visible as a
        large busy_seconds."""
        import contextlib

        @contextlib.contextmanager
        def _cm():
            done = threading.Event()
            since = time.time()
            beaten = []

            def loop() -> None:
                # Quick units of work never beat from here (no Redis traffic per record).
                wait = min(self.every, 3.0)
                while not done.wait(wait):
                    beaten.append(1)
                    self.beat(force=True, state="busy", busy_since=int(since),
                              busy_seconds=int(time.time() - since), **info)
                    wait = self.every

            t = threading.Thread(target=loop, name=f"heartbeat-busy-{self.worker_type}", daemon=True)
            t.start()
            try:
                yield
            finally:
                done.set()
                t.join(timeout=2)
                for k in (*info, "busy_since", "busy_seconds"):
                    self.extra.pop(k, None)
                if beaten:
                    self.beat(force=True, state="idle", last_work_seconds=round(time.time() - since, 1))

        return _cm()

    def start_background(self) -> None:
        """Beats from a daemon thread for workers whose unit of work can
        legitimately block for many minutes (ingestion of a 17M-row file is
        one long statement sequence). Liveness then means "process alive and
        able to reach Redis"; callers annotate progress via beat(...)."""
        import threading

        def loop() -> None:
            while True:
                self.beat(force=True)
                time.sleep(self.every)

        threading.Thread(target=loop, name=f"heartbeat-{self.worker_type}", daemon=True).start()


class RevokedDuringRetry(Exception):
    pass


class ReliableConsumer:
    """Single-threaded consume -> handle -> commit loop with the guarantees
    described in the module docstring. ``handler(event_dict, msg)`` must be
    idempotent (at-least-once delivery)."""

    def __init__(
        self,
        *,
        worker_type: str,
        topics: list[str],
        group_id: str,
        handler: Callable[[dict, object], None],
        max_attempts: int = 5,
        dlq_topic_for: Callable[[str], str] | None = None,
        max_poll_interval_ms: int = 300_000,
        extra_config: dict | None = None,
    ):
        self.worker_type = worker_type
        self.topics = topics
        self.group_id = group_id
        self.handler = handler
        self.max_attempts = max_attempts
        self.dlq_topic_for = dlq_topic_for or (lambda t: f"{t}.dlq")
        self.hb = Heartbeat(worker_type)
        self._revoked: set[tuple[str, int]] = set()
        conf = {
            "bootstrap.servers": settings.kafka_bootstrap_servers,
            "group.id": group_id,
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
            "max.poll.interval.ms": max_poll_interval_ms,
            "session.timeout.ms": 45_000,
        }
        conf.update(extra_config or {})
        self.consumer = Consumer(conf)
        from app.kafka.watchdog import ConsumerWatchdog
        self.watchdog = ConsumerWatchdog(self.consumer, worker_type)
        self.exit_code = 0

    # -- rebalance --------------------------------------------------------
    def _on_assign(self, consumer, partitions):
        logger.info("consumer.assigned", worker_type=self.worker_type,
                    partitions=[f"{p.topic}[{p.partition}]" for p in partitions])
        for p in partitions:
            self._revoked.discard((p.topic, p.partition))

    def _on_revoke(self, consumer, partitions):
        logger.info("consumer.revoked", worker_type=self.worker_type,
                    partitions=[f"{p.topic}[{p.partition}]" for p in partitions])
        for p in partitions:
            self._revoked.add((p.topic, p.partition))

    # -- helpers ----------------------------------------------------------
    def _wait(self, msg, seconds: float) -> None:
        """Back off without leaving the group: pause the record's partition
        and keep polling (which serves rebalance callbacks)."""
        key = (msg.topic(), msg.partition())
        if key in self._revoked:
            raise RevokedDuringRetry()
        tp = TopicPartition(msg.topic(), msg.partition())
        self.consumer.pause([tp])
        deadline = time.time() + seconds
        self.hb.beat(force=True, state="backoff", retry_in_s=round(seconds, 1))
        try:
            while time.time() < deadline and not shutdown_requested():
                self.hb.beat()
                extra = self.consumer.poll(min(1.0, max(0.05, deadline - time.time())))
                if extra is not None and not extra.error():
                    # Another (unpaused) partition delivered while we wait: rewind it so
                    # it is consumed again in order after this record resolves.
                    self.consumer.seek(TopicPartition(extra.topic(), extra.partition(), extra.offset()))
                if key in self._revoked:
                    raise RevokedDuringRetry()
            if key in self._revoked:
                raise RevokedDuringRetry()
        finally:
            if (msg.topic(), msg.partition()) not in self._revoked:
                try:
                    self.consumer.resume([tp])
                except KafkaException:
                    pass

    def _dead_letter(self, msg, event, exc: BaseException, attempts: int) -> None:
        dlq = self.dlq_topic_for(msg.topic())
        envelope = {
            "source_topic": msg.topic(),
            "source_partition": msg.partition(),
            "source_offset": msg.offset(),
            "consumer_group": self.group_id,
            "error_type": type(exc).__name__,
            "error": str(exc)[:500],
            "attempts": attempts,
            "dead_lettered_at": int(time.time()),
            "event": event,
        }
        key = (msg.key() or b"").decode("utf-8", "replace") or "none"
        publish(dlq, key, envelope)  # raises PublishError -> treated as infrastructure, retried
        metrics.incr(f"consumer:{self.worker_type}:dead_lettered")
        logger.error("consumer.dead_lettered", worker_type=self.worker_type, topic=msg.topic(),
                     partition=msg.partition(), offset=msg.offset(), dlq=dlq, error_type=type(exc).__name__)

    def _process(self, msg) -> bool:
        """Processes one record until resolved. Returns False if the
        partition was revoked mid-retry (record left uncommitted)."""
        try:
            event = json.loads(msg.value())
        except (ValueError, TypeError) as exc:
            event = {"raw": (msg.value() or b"")[:2000].decode("utf-8", "replace")}
            self._resolve_poison(msg, event, exc, 1)
            return True

        attempt = 0
        infra_attempt = 0
        while not shutdown_requested():
            attempt += 1
            try:
                payload = event.get("payload") if isinstance(event, dict) else None
                with self.hb.busy(event_type=str(event.get("event_type", ""))[:60] if isinstance(event, dict) else "",
                                  campaign_run_id=(payload or {}).get("campaign_run_id")
                                  if isinstance(payload, dict) else None,
                                  attempt=attempt):
                    self.handler(event, msg)
                return True
            except RevokedDuringRetry:
                raise
            except Exception as exc:  # noqa: BLE001 - classified below
                if is_infrastructure_error(exc):
                    infra_attempt += 1
                    attempt -= 1  # outages don't count towards the poison budget
                    delay = backoff_delay(infra_attempt, cap=30.0)
                    metrics.incr(f"consumer:{self.worker_type}:infra_retries")
                    logger.warning("consumer.infrastructure_error", worker_type=self.worker_type,
                                   error_type=type(exc).__name__, error=str(exc)[:300], retry_in_s=round(delay, 1))
                elif attempt >= self.max_attempts:
                    self._resolve_poison(msg, event, exc, attempt)
                    return True
                else:
                    delay = backoff_delay(attempt, base=1.0, cap=15.0)
                    metrics.incr(f"consumer:{self.worker_type}:retries")
                    logger.warning("consumer.handler_failed", worker_type=self.worker_type, attempt=attempt,
                                   error_type=type(exc).__name__, error=str(exc)[:300], retry_in_s=round(delay, 1))
                try:
                    self._wait(msg, delay)
                except RevokedDuringRetry:
                    logger.info("consumer.retry_abandoned_revoked", topic=msg.topic(), partition=msg.partition())
                    return False
        return False

    def _resolve_poison(self, msg, event, exc, attempts) -> None:
        n = 0
        while not shutdown_requested():
            n += 1
            try:
                self._dead_letter(msg, event, exc, attempts)
                return
            except Exception as dlq_exc:  # noqa: BLE001 - DLQ unavailable = infrastructure
                logger.error("consumer.dlq_publish_failed", error=str(dlq_exc)[:200])
                self._wait(msg, backoff_delay(n))

    def _commit(self, msg) -> None:
        while True:
            try:
                self.consumer.commit(message=msg, asynchronous=False)
                return
            except KafkaException as exc:
                # Rebalance in progress / coordinator moved: the record will be
                # redelivered to whoever owns the partition - handlers are idempotent.
                logger.warning("consumer.commit_failed", error=str(exc)[:200])
                return

    def run(self, on_idle: Callable[[], None] | None = None) -> None:
        self.consumer.subscribe(self.topics, on_assign=self._on_assign, on_revoke=self._on_revoke)
        logger.info("consumer.start", worker_type=self.worker_type, topics=self.topics, group=self.group_id)
        try:
            while not shutdown_requested():
                self.hb.extra.update(state="idle")
                self.hb.extra.pop("retry_in_s", None)
                self.hb.beat()
                reason = self.watchdog.check()
                if reason:
                    self.exit_code = WATCHDOG_EXIT_CODE  # Docker restarts us with a fresh client
                    break
                msg = self.consumer.poll(1.0)
                if msg is not None:
                    self.watchdog.progressed()
                if msg is None:
                    if on_idle:
                        on_idle()
                    continue
                if msg.error():
                    logger.error("consumer.consume_error", worker_type=self.worker_type, error=str(msg.error()))
                    continue
                if self._process(msg):
                    self._commit(msg)
                if on_idle:
                    on_idle()
        finally:
            try:
                self.consumer.close()  # commits nothing implicitly (auto-commit off); leaves group cleanly
            except Exception:  # noqa: BLE001
                pass
            logger.info("consumer.stopped", worker_type=self.worker_type)
        if self.exit_code:
            raise SystemExit(self.exit_code)


class ConcurrentConsumer(ReliableConsumer):
    """ReliableConsumer that handles up to ``concurrency`` records at once,
    for long, independent units of work (a run's audience build or
    initialisation). With one record at a time, a run whose event landed on
    a partition owned by a busy worker waited for that worker's current run
    however many replicas there were (148 s in staging for a 100k run
    behind a 2.5M one).

    Offsets: per partition, only up to the lowest record still in progress
    is committed, so a crash or rebalance redelivers every unfinished
    record (handlers are idempotent and guarded: a duplicate of a record in
    progress elsewhere backs off until it finishes, then only verifies).
    Retry semantics per record are those of ReliableConsumer: outages are
    retried indefinitely with backoff, other failures a bounded number of
    times, then dead-lettered. While all slots are busy, partitions are
    paused and polling continues, so the consumer stays in the group."""

    def __init__(self, *, concurrency: int = 2, **kw):
        super().__init__(**kw)
        self.concurrency = max(1, concurrency)
        from concurrent.futures import ThreadPoolExecutor
        self.pool = ThreadPoolExecutor(max_workers=self.concurrency, thread_name_prefix=f"{self.worker_type}-work")
        self._lock = threading.Lock()
        self._inflight: dict[tuple[str, int], dict[int, bool]] = {}  # tp -> {offset: done}
        self._active: dict[int, dict] = {}  # offset key -> info (heartbeat)
        self._paused_all = False

    def _on_revoke(self, consumer, partitions):
        super()._on_revoke(consumer, partitions)
        with self._lock:
            for p in partitions:
                self._inflight.pop((p.topic, p.partition), None)  # never commit for a lost partition

    def _handle_in_thread(self, msg) -> None:
        tp = (msg.topic(), msg.partition())
        try:
            event = json.loads(msg.value())
        except (ValueError, TypeError) as exc:
            event = {"raw": (msg.value() or b"")[:2000].decode("utf-8", "replace")}
            self._dead_letter_with_retry(msg, event, exc, 1)
            return self._done(tp, msg.offset())
        payload = event.get("payload") if isinstance(event, dict) else None
        info = {"event_type": str(event.get("event_type", ""))[:60] if isinstance(event, dict) else "",
                "campaign_run_id": payload.get("campaign_run_id") if isinstance(payload, dict) else None,
                "since": int(time.time())}
        with self._lock:
            self._active[id(msg)] = info
        attempt = infra_attempt = 0
        try:
            while not shutdown_requested():
                if tp in self._revoked:
                    return  # the new owner re-processes it
                attempt += 1
                try:
                    self.handler(event, msg)
                    return self._done(tp, msg.offset())
                except Exception as exc:  # noqa: BLE001 - classified below
                    if is_infrastructure_error(exc):
                        infra_attempt += 1
                        attempt -= 1
                        delay = backoff_delay(infra_attempt, cap=30.0)
                        metrics.incr(f"consumer:{self.worker_type}:infra_retries")
                        logger.warning("consumer.infrastructure_error", worker_type=self.worker_type,
                                       error_type=type(exc).__name__, error=str(exc)[:300], retry_in_s=round(delay, 1))
                    elif attempt >= self.max_attempts:
                        self._dead_letter_with_retry(msg, event, exc, attempt)
                        return self._done(tp, msg.offset())
                    else:
                        delay = backoff_delay(attempt, base=1.0, cap=15.0)
                        metrics.incr(f"consumer:{self.worker_type}:retries")
                        logger.warning("consumer.handler_failed", worker_type=self.worker_type, attempt=attempt,
                                       error_type=type(exc).__name__, error=str(exc)[:300], retry_in_s=round(delay, 1))
                    sleep_interruptible(delay)
        finally:
            with self._lock:
                self._active.pop(id(msg), None)

    def _dead_letter_with_retry(self, msg, event, exc, attempts) -> None:
        n = 0
        while not shutdown_requested():
            n += 1
            try:
                self._dead_letter(msg, event, exc, attempts)
                return
            except Exception as dlq_exc:  # noqa: BLE001 - DLQ unavailable = infrastructure
                logger.error("consumer.dlq_publish_failed", error=str(dlq_exc)[:200])
                sleep_interruptible(backoff_delay(n))

    def _done(self, tp, offset: int) -> None:
        with self._lock:
            part = self._inflight.get(tp)
            if part is not None and offset in part:
                part[offset] = True

    def _commit_ready(self) -> None:
        """Commits, per partition, past every leading finished record."""
        commits = []
        with self._lock:
            for (topic, p), offs in self._inflight.items():
                upto = None
                for off in sorted(offs):
                    if not offs[off]:
                        break
                    upto = off
                if upto is not None:
                    for off in [o for o in offs if o <= upto]:
                        del offs[off]
                    commits.append(TopicPartition(topic, p, upto + 1))
        if commits:
            try:
                self.consumer.commit(offsets=commits, asynchronous=False)
            except KafkaException as exc:
                logger.warning("consumer.commit_failed", error=str(exc)[:200])

    def _busy_count(self) -> int:
        with self._lock:
            return sum(1 for offs in self._inflight.values() for done in offs.values() if not done)

    def _beat(self) -> None:
        with self._lock:
            active = list(self._active.values())
        if active:
            self.hb.beat(force=True, state="busy", in_progress=len(active),
                         runs=[a["campaign_run_id"] for a in active],
                         busy_seconds=int(time.time() - min(a["since"] for a in active)))
        else:
            self.hb.extra.pop("runs", None)
            self.hb.beat(state="idle", in_progress=0)

    def run(self, on_idle: Callable[[], None] | None = None) -> None:
        self.consumer.subscribe(self.topics, on_assign=self._on_assign, on_revoke=self._on_revoke)
        logger.info("consumer.start", worker_type=self.worker_type, topics=self.topics, group=self.group_id,
                    concurrency=self.concurrency)
        last_beat = 0.0
        try:
            while not shutdown_requested():
                if time.time() - last_beat >= self.hb.every:
                    self._beat()
                    last_beat = time.time()
                busy = self._busy_count()
                if busy >= self.concurrency and not self._paused_all:
                    self.consumer.pause(self.consumer.assignment())
                    self._paused_all = True
                elif busy < self.concurrency and self._paused_all:
                    self.consumer.resume(self.consumer.assignment())
                    self._paused_all = False
                reason = self.watchdog.check(paused=self._paused_all)
                if reason:
                    self.exit_code = WATCHDOG_EXIT_CODE
                    break
                msg = self.consumer.poll(0.5)
                self._commit_ready()
                if msg is None or msg.error():
                    if msg is not None:
                        logger.error("consumer.consume_error", worker_type=self.worker_type, error=str(msg.error()))
                    continue
                self.watchdog.progressed()
                if self._paused_all:
                    # Delivered from a partition assigned after the pause: rewind, never skip.
                    self.consumer.seek(TopicPartition(msg.topic(), msg.partition(), msg.offset()))
                    self.consumer.pause(self.consumer.assignment())
                    continue
                tp = (msg.topic(), msg.partition())
                with self._lock:
                    self._inflight.setdefault(tp, {})[msg.offset()] = False
                self.pool.submit(self._handle_in_thread, msg)
        finally:
            # Let work in progress finish (its offsets are committed below);
            # what does not finish is redelivered to the next owner.
            self.pool.shutdown(wait=True)
            self._commit_ready()
            try:
                self.consumer.close()
            except Exception:  # noqa: BLE001
                pass
            logger.info("consumer.stopped", worker_type=self.worker_type)
        if self.exit_code:
            raise SystemExit(self.exit_code)
