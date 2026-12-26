"""Kafka producer with confirmed delivery (Phase 2, D-5).

Every produce() carries a delivery-report callback, and every publish
function waits for those reports: a record counts as published only when
the broker acknowledged it. flush() returning with records still queued
(timeout) and per-record delivery errors are both reported to the caller -
never silently dropped (the previous implementation ignored both).

Producer settings (single-broker deployment, replication factor 1):

* ``acks=all`` + ``enable.idempotence=true``: with RF=1 "all in-sync
  replicas" is just the leader, so this is equivalent to acks=1 in
  durability terms - a lost broker volume still loses acknowledged data.
  Idempotence still matters: it stops librdkafka's internal retries from
  writing the same record twice or reordering records within a partition.
* ``message.timeout.ms`` bounds how long librdkafka retries a record
  before reporting it failed; ``flush`` waits slightly longer than that.

See docs/architecture.md "Kafka delivery guarantees" for the limits.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field

from confluent_kafka import KafkaError, KafkaException, Producer

from app.core.config import get_settings
from app.core.logging import get_logger

settings = get_settings()
logger = get_logger(component="kafka_producer")

_producer: Producer | None = None
_producer_lock = threading.Lock()

# librdkafka gives up on (and reports) a record after this long.
MESSAGE_TIMEOUT_MS = 30_000
# flush() must outlive MESSAGE_TIMEOUT_MS so every record gets a final
# delivery report (success or failure) before we return.
FLUSH_TIMEOUT_S = MESSAGE_TIMEOUT_MS / 1000 + 5


class PublishError(RuntimeError):
    """Raised when one or more records were not acknowledged by the broker."""

    def __init__(self, message: str, failed: list[int] | None = None):
        super().__init__(message)
        self.failed = failed or []


def producer_config() -> dict:
    return {
        "bootstrap.servers": settings.kafka_bootstrap_servers,
        "acks": "all",
        "enable.idempotence": True,
        "message.timeout.ms": MESSAGE_TIMEOUT_MS,
        "linger.ms": 5,
        "compression.type": "lz4",
        "queue.buffering.max.messages": 500_000,
    }


def get_producer() -> Producer:
    global _producer
    with _producer_lock:
        if _producer is None:
            _producer = Producer(producer_config())
        return _producer


def _discard_if_fatal(exc: KafkaException, producer: Producer) -> None:
    """A fatal error (e.g. idempotent OUT_OF_ORDER_SEQUENCE_NUMBER after a
    broker restart or data loss) leaves the producer permanently unusable:
    drop the shared instance so the next call builds a fresh one instead of
    failing every batch forever. Unacknowledged records are retried by the
    caller (the outbox keeps them unpublished)."""
    global _producer
    err = exc.args[0] if exc.args else None
    if isinstance(err, KafkaError) and err.fatal():
        with _producer_lock:
            if _producer is producer:
                _producer = None
        logger.error("kafka.producer_fatal_reset", error=str(err))


def close_producer(timeout: float = FLUSH_TIMEOUT_S) -> int:
    """Flushes outstanding records at shutdown; returns how many were left."""
    global _producer
    with _producer_lock:
        if _producer is None:
            return 0
        remaining = _producer.flush(timeout)
        _producer = None
        return remaining


@dataclass
class BatchResult:
    total: int
    acked: list[int] = field(default_factory=list)
    failed: dict[int, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.failed and len(self.acked) == self.total


def _encode(payload: dict) -> bytes:
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def produce_batch(records: list[tuple[str, str, dict]], *, producer: Producer | None = None) -> BatchResult:
    """Produces (topic, key, payload) records and waits for every delivery
    report. Returns which input indexes were acknowledged and which failed;
    never raises for per-record failures (callers decide - the outbox relay
    marks only acked rows published, bulk publishers raise)."""
    producer = producer or get_producer()
    result = BatchResult(total=len(records))
    reported: set[int] = set()

    def _on_delivery(idx: int):
        def cb(err: KafkaError | None, _msg) -> None:
            reported.add(idx)
            if err is None:
                result.acked.append(idx)
            else:
                result.failed[idx] = str(err)

        return cb

    try:
        for idx, (topic, key, payload) in enumerate(records):
            while True:
                try:
                    producer.produce(topic, key=key.encode("utf-8"), value=_encode(payload),
                                     on_delivery=_on_delivery(idx))
                    break
                except BufferError:
                    # Local queue full - serve delivery reports to drain it, then retry.
                    producer.poll(0.5)
            producer.poll(0)
        remaining = producer.flush(FLUSH_TIMEOUT_S)
    except KafkaException as exc:
        _discard_if_fatal(exc, producer)
        raise
    if remaining:
        logger.error("kafka.flush_incomplete", remaining=remaining, total=len(records))
    for idx in range(len(records)):
        if idx not in reported:
            result.failed[idx] = "no delivery report before flush timeout"
    if result.failed:
        sample = next(iter(result.failed.values()))
        logger.error("kafka.delivery_failed", failed=len(result.failed), total=len(records), sample_error=sample)
    return result


def publish(topic: str, key: str, payload: dict) -> None:
    """Publishes one record; raises PublishError unless the broker acked it."""
    res = produce_batch([(topic, key, payload)])
    if not res.ok:
        raise PublishError(f"publish to {topic} not acknowledged: {res.failed.get(0)}", failed=[0])


def publish_batch(records: list[tuple[str, str, dict]]) -> int:
    """Publishes many records; raises PublishError if ANY record was not
    acknowledged (callers of bulk publishing re-run their idempotent
    publish loop rather than track partial success). Returns the count."""
    if not records:
        return 0
    res = produce_batch(records)
    if not res.ok:
        raise PublishError(
            f"{len(res.failed)}/{len(records)} records not acknowledged", failed=sorted(res.failed)
        )
    return len(records)
