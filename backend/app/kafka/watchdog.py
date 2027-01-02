"""Consumer stall watchdog (Phase 3 §2): automatic recovery after Kafka
data loss.

When the broker loses its data and the topics are recreated (same cluster
id - CLUSTER_ID is pinned in compose), long-lived consumers keep fetch
positions from the destroyed topics and silently stop consuming some
partitions (Phase 2 fault test F14). The fix is a process restart; this
watchdog detects the condition and asks the worker to exit so Docker's
restart policy brings it back with a fresh client.

Checked every CHECK_INTERVAL_S on the partitions currently assigned:

  1. position beyond the partition's end offset  -> state from a destroyed
     topic (definitive, restart now)
  2. end offset lower than previously observed   -> topic recreated
  3. lag > 0 with no record received for STALL_S, while the worker is not
     deliberately paused                          -> stalled

No false positives when idle (no lag) or when the worker pauses on purpose
(callers pass paused=True: dispatch kill switch, backoff). Restart loops
are bounded: at most RESTART_BUDGET watchdog exits per hour per worker
type (counted in Redis); past that the watchdog only reports, so the
alerting layer surfaces it instead of the container flapping.
"""

from __future__ import annotations

import time

from confluent_kafka import OFFSET_INVALID, TopicPartition

from app.core.logging import get_logger
from app.observability import metrics

logger = get_logger(component="kafka_watchdog")

CHECK_INTERVAL_S = 60.0
STALL_S = 600.0
RESTART_BUDGET = 3
BUDGET_WINDOW_S = 3600


class ConsumerWatchdog:
    def __init__(self, consumer, worker_type: str, *, check_interval: float = CHECK_INTERVAL_S,
                 stall_seconds: float = STALL_S, redis_client=None, offsets_client=None):
        self.consumer = consumer
        self.worker_type = worker_type
        self.check_interval = check_interval
        self.stall_seconds = stall_seconds
        self._redis = redis_client
        self._next = time.monotonic() + check_interval
        self._last_progress = time.monotonic()
        self._highs: dict[tuple[str, int], int] = {}
        self._lag_since: float | None = None
        self._probe = offsets_client

    def progressed(self) -> None:
        """Call whenever a record was received."""
        self._last_progress = time.monotonic()
        self._lag_since = None

    def _redis_client(self):
        if self._redis is None:
            from app.redis.client import get_redis
            self._redis = get_redis()
        return self._redis

    def _budget_allows_restart(self) -> bool:
        try:
            r = self._redis_client()
            key = f"kafka:watchdog:restarts:{self.worker_type}"
            n = r.incr(key)
            if n == 1:
                r.expire(key, BUDGET_WINDOW_S)
            return n <= RESTART_BUDGET
        except Exception:  # noqa: BLE001 - Redis down: allow the restart (it is the safe direction)
            return True

    def _offsets_client(self):
        """End offsets are read through a separate, idle client: on the
        working consumer each request waits behind that consumer's pending
        fetch (up to fetch.wait.max.ms), so checking 12 partitions stalled
        a single-replica dispatch worker for about 5 s every minute once
        backlogs became small. The probe never subscribes or commits."""
        if self._probe is None:
            try:
                from confluent_kafka import Consumer

                from app.core.config import get_settings
                self._probe = Consumer({"bootstrap.servers": get_settings().kafka_bootstrap_servers,
                                        "group.id": f"watchdog-probe-{self.worker_type}",
                                        "enable.auto.commit": False})
            except Exception:  # noqa: BLE001 - fall back to the working consumer
                return self.consumer
        return self._probe

    def diagnose(self, *, paused: bool = False) -> str | None:
        """Returns a reason when the consumer is broken, else None. Pure
        evaluation (no rate limiting) - see check()."""
        try:
            assigned = self.consumer.assignment()
        except Exception:  # noqa: BLE001
            return None
        if not assigned:
            return None
        positions = {(tp.topic, tp.partition): tp.offset for tp in self.consumer.position(assigned)}
        # No fetch position yet (nothing received on that partition since this
        # process started): the group's committed offset is where it stands.
        unknown = [tp for tp in assigned if positions.get((tp.topic, tp.partition), OFFSET_INVALID) < 0]
        if unknown:
            try:
                for tp in self.consumer.committed(unknown, timeout=5):
                    positions[(tp.topic, tp.partition)] = tp.offset
            except Exception:  # noqa: BLE001 - broker unreachable: judge on the next check
                return None
        lag = 0
        for tp in assigned:
            k = (tp.topic, tp.partition)
            try:
                low, high = self._offsets_client().get_watermark_offsets(
                    TopicPartition(tp.topic, tp.partition), timeout=5, cached=False)
            except Exception:  # noqa: BLE001 - broker unreachable: librdkafka reconnects by itself
                self._reset_probe()
                return None
            prev = self._highs.get(k)
            self._highs[k] = high
            if prev is not None and high < prev:
                return f"end offset of {tp.topic}[{tp.partition}] went backwards ({prev} -> {high}): topic recreated"
            pos = positions.get(k, OFFSET_INVALID)
            if pos >= 0 and high >= 0 and pos > high:
                return f"position {pos} beyond end {high} of {tp.topic}[{tp.partition}]: stale state from a lost topic"
            if pos >= 0:
                lag += max(0, high - pos)
            # neither a position nor a committed offset: no measurable lag (an
            # idle consumer must never look stalled because of old history)
        now = time.monotonic()
        if lag <= 0 or paused:
            self._lag_since = None
            return None
        if self._lag_since is None:
            self._lag_since = now
        idle_for = now - max(self._last_progress, self._lag_since)
        if idle_for >= self.stall_seconds:
            return f"lag {lag} with no record received for {int(idle_for)} s"
        return None

    def _reset_probe(self) -> None:
        probe, self._probe = self._probe, None
        if probe is not None and probe is not self.consumer:
            try:
                probe.close()
            except Exception:  # noqa: BLE001
                pass

    def check(self, *, paused: bool = False) -> str | None:
        """Rate-limited diagnose(). Returns a reason when the worker should
        exit for a restart (budget permitting), else None."""
        now = time.monotonic()
        if now < self._next:
            return None
        self._next = now + self.check_interval
        reason = self.diagnose(paused=paused)
        if reason is None:
            return None
        metrics.incr(f"kafka:watchdog:{self.worker_type}:detections")
        if not self._budget_allows_restart():
            logger.error("kafka.watchdog_restart_budget_exhausted", worker_type=self.worker_type, reason=reason)
            metrics.gauge(f"kafka:watchdog:{self.worker_type}:stuck", 1)
            return None
        logger.error("kafka.watchdog_restart", worker_type=self.worker_type, reason=reason)
        return reason
