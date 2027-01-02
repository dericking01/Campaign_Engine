"""Per-run and per-channel send rates (gateway submissions per second).

The dispatch workers count every gateway submission in one Redis counter
per run and second and one per channel and second (two-minute TTL). The
dispatch feeder sizes its release windows from the channel rate, and the
run monitor shows each run's actual rate. Best effort: a Redis error
never affects sending.
"""

from __future__ import annotations

import time

from app.core.logging import get_logger
from app.redis.client import get_redis

logger = get_logger(component="run_rates")

RUN_KEY = "campaign:rate:run:{}:{}"
CHANNEL_KEY = "campaign:rate:channel:{}:{}"
TTL_SECONDS = 120


def record(run_id: int, channel: str, n: int = 1) -> None:
    sec = int(time.time())
    try:
        p = get_redis().pipeline(transaction=False)
        for k in (RUN_KEY.format(run_id, sec), CHANNEL_KEY.format(channel.upper(), sec)):
            p.incrby(k, n)
            p.expire(k, TTL_SECONDS)
        p.execute()
    except Exception as exc:  # noqa: BLE001 - a missed count only skews the display
        logger.debug("run_rates.record_failed", error=type(exc).__name__)


def _rate(fmt: str, ident, seconds: int) -> float | None:
    # The current second is still filling, so average the ``seconds`` before it.
    now = int(time.time())
    keys = [fmt.format(ident, s) for s in range(now - seconds, now)]
    try:
        vals = get_redis().mget(keys)
    except Exception:  # noqa: BLE001
        return None
    return sum(int(v) for v in vals if v) / float(seconds)


def run_tps(run_id: int, seconds: int = 30) -> float | None:
    return _rate(RUN_KEY, run_id, seconds)


def channel_tps(channel: str, seconds: int = 30) -> float | None:
    return _rate(CHANNEL_KEY, channel.upper(), seconds)
