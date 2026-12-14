"""Lightweight Redis-backed metrics (Phase 2 §14) - no monitoring stack.

* counters: ``metrics:counters`` hash (monotonic totals since Redis start)
* rates:    ``metrics:rate:<name>:<epoch-second>`` keys (TTL 15 min), read
            back as per-second series / moving averages
* gauges:   ``metrics:gauges`` hash of ``name -> "value|unix_ts"``

Recording a metric must never break business processing: every call
swallows Redis errors (a dead Redis is already surfaced through dispatch
failing closed and through heartbeats/health checks).
"""

from __future__ import annotations

import time

from app.core.logging import get_logger
from app.redis.client import get_redis

logger = get_logger(component="metrics")

COUNTERS_KEY = "metrics:counters"
GAUGES_KEY = "metrics:gauges"
RATE_TTL_SECONDS = 900
_last_error_log = 0.0


def _swallow(exc: Exception) -> None:
    global _last_error_log
    if time.time() - _last_error_log > 60:
        _last_error_log = time.time()
        logger.warning("metrics.redis_unavailable", error=type(exc).__name__)


def incr(name: str, n: int = 1, *, rate: bool = False) -> None:
    if n <= 0:
        return
    try:
        pipe = get_redis().pipeline(transaction=False)
        pipe.hincrby(COUNTERS_KEY, name, n)
        if rate:
            key = f"metrics:rate:{name}:{int(time.time())}"
            pipe.incrby(key, n)
            pipe.expire(key, RATE_TTL_SECONDS)
        pipe.execute()
    except Exception as exc:  # noqa: BLE001 - metrics are best-effort by design
        _swallow(exc)


def gauge(name: str, value: float) -> None:
    try:
        get_redis().hset(GAUGES_KEY, name, f"{value}|{int(time.time())}")
    except Exception as exc:  # noqa: BLE001
        _swallow(exc)


def observe(name: str, seconds: float) -> None:
    """Duration observation: keeps count/sum/max counters plus the last value."""
    try:
        pipe = get_redis().pipeline(transaction=False)
        pipe.hincrby(COUNTERS_KEY, f"{name}:count", 1)
        pipe.hincrbyfloat(COUNTERS_KEY, f"{name}:sum_s", seconds)
        pipe.hset(GAUGES_KEY, f"{name}:last_s", f"{seconds}|{int(time.time())}")
        pipe.execute()
    except Exception as exc:  # noqa: BLE001
        _swallow(exc)


def rate_series(name: str, seconds: int = 60, *, now: int | None = None) -> list[int]:
    """Per-second counts for the last ``seconds`` complete seconds (oldest first)."""
    now = int(now or time.time())
    keys = [f"metrics:rate:{name}:{s}" for s in range(now - seconds, now)]
    vals = get_redis().mget(keys)
    return [int(v or 0) for v in vals]


def read_all() -> dict:
    r = get_redis()
    counters = {k.decode(): float(v) for k, v in r.hgetall(COUNTERS_KEY).items()}
    gauges = {}
    for k, v in r.hgetall(GAUGES_KEY).items():
        val, _, ts = v.decode().partition("|")
        gauges[k.decode()] = {"value": float(val), "age_s": int(time.time()) - int(ts or 0)}
    return {"counters": counters, "gauges": gauges}
