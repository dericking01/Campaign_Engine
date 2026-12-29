"""Shared, atomic, fail-closed dispatch rate limiter (Phase 2 §11).

One Lua script in the single shared Redis enforces, per dispatch attempt:

1. **Per-channel pacing** - a reservation-style GCRA: each call reserves
   the next free slot ``slot = max(now, TAT)`` and advances
   ``TAT = slot + 1/rate``. The caller sleeps until its slot, then sends.
   Because TAT advances from the previous *slot* (not from "now"), timing
   jitter of the caller never loses capacity - the defect of the previous
   check-then-poll design, which also quantised to 20 ms polls and so
   capped a sequential worker far below its allocation.
2. **Strict per-second caps** - the number of slots reserved inside any
   wall-clock second is capped at the channel rate and, across all
   channels, at the global ceiling (keys ``...:sec:<epoch>``). This is the
   "no burst" guarantee: there is no burst allowance at all, even after
   an idle period or a Redis restart (an absent TAT means "next slot is
   now", never "a bucket full of tokens").

Time comes from Redis ``TIME`` inside the script, so every worker on every
host shares one clock - client clock skew cannot loosen the limit.

Fail-closed: any Redis error raises RateLimiterUnavailable. Callers must
not dispatch without a reserved slot (dispatch workers back off and retry
- see app.services.dispatch_service).

Limits have ONE authoritative source each (Phase 2, no DB/env conflict):
channel allocations come from ``campaign.channel_configs.tps_allocation``
(refreshed every LIMITS_REFRESH_SECONDS); the global ceiling is
``settings.global_tps_limit`` (env GLOBAL_TPS_LIMIT, the hard safety
ceiling). A channel allocation is that channel's own cap, not a reserved
share: all channels draw from the single global per-second budget, so one
active channel may use the whole effective ceiling while concurrent
channels together never exceed it. Allocations may therefore sum above the
global ceiling; each one is capped at it. Production: ceiling 200 with a
2.5 % margin = 195 TPS effective, globally and per channel.

Keys are built inside the script (per-second counters), which is fine for
the single Redis instance this system uses (not Redis Cluster-safe).
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from redis.exceptions import NoScriptError
from sqlalchemy import text

from app.core.config import get_settings
from app.core.logging import get_logger
from app.redis.client import get_redis

settings = get_settings()
logger = get_logger(component="ratelimit")

KEY_PREFIX = "campaign:ratelimit"
KEY_TTL_SECONDS = 30
MAX_AHEAD_SECONDS = 2.0  # never reserve a slot further than this in the future
LIMITS_REFRESH_SECONDS = 30.0

_RESERVE_SCRIPT = """
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
local rate_c = tonumber(ARGV[1])
local rate_g = tonumber(ARGV[2])
local max_ahead = tonumber(ARGV[3])
local ttl = tonumber(ARGV[4])
local interval = 1.0 / rate_c
local tat = tonumber(redis.call('GET', KEYS[1]) or '0')
local slot = math.max(now, tat)
for i = 1, 4 do
  if slot - now > max_ahead then
    return {0, tostring(slot - now - max_ahead)}
  end
  local sec = math.floor(slot)
  local ck = KEYS[2] .. sec
  local gk = KEYS[3] .. sec
  local cc = tonumber(redis.call('GET', ck) or '0')
  local gc = tonumber(redis.call('GET', gk) or '0')
  if cc < rate_c and gc < rate_g then
    redis.call('INCR', ck)
    redis.call('EXPIRE', ck, ttl)
    redis.call('INCR', gk)
    redis.call('EXPIRE', gk, ttl)
    redis.call('SET', KEYS[1], tostring(slot + interval), 'EX', ttl)
    return {1, tostring(slot - now)}
  end
  slot = sec + 1
end
return {0, '0.05'}
"""


class RateLimiterUnavailable(RuntimeError):
    """Redis (or the limits source) is unavailable - dispatch must not proceed."""


@dataclass(frozen=True)
class Limits:
    channel: dict[str, float]
    global_tps: float
    loaded_at: float


_limits: Limits | None = None
_limits_lock = threading.Lock()
_script_sha: str | None = None


def load_limits_from_db(conn) -> dict[str, float]:
    rows = conn.execute(
        text("SELECT channel, tps_allocation FROM campaign.channel_configs WHERE is_active")
    ).all()
    return {r.channel: float(r.tps_allocation) for r in rows}


def get_limits(force: bool = False) -> Limits:
    global _limits
    with _limits_lock:
        if not force and _limits is not None and time.time() - _limits.loaded_at < LIMITS_REFRESH_SECONDS:
            return _limits
        try:
            from app.core.db import engine

            with engine.connect() as conn:
                channel = load_limits_from_db(conn)
        except Exception as exc:
            if _limits is not None:
                # Keep enforcing the last known limits rather than failing open or
                # stopping dispatch because of a momentary DB hiccup.
                logger.warning("ratelimit.limits_refresh_failed", error=type(exc).__name__)
                return _limits
            raise RateLimiterUnavailable(f"cannot load channel limits: {type(exc).__name__}") from exc
        channel = {c: min(v, float(settings.global_tps_limit)) for c, v in channel.items()}
        _limits = Limits(channel=channel, global_tps=float(settings.global_tps_limit), loaded_at=time.time())
        return _limits


def set_limits_for_tests(channel: dict[str, float], global_tps: float) -> None:
    global _limits
    _limits = Limits(channel=channel, global_tps=global_tps, loaded_at=float("inf"))


def _keys(channel: str) -> list[str]:
    c = channel.lower()
    return [f"{KEY_PREFIX}:channel:{c}:tat", f"{KEY_PREFIX}:channel:{c}:sec:", f"{KEY_PREFIX}:global:sec:"]


def effective_factor() -> float:
    """Share of each configured cap the limiter actually reserves."""
    margin = min(max(settings.dispatch_tps_safety_margin_pct, 0.0), 50.0)
    return 1.0 - margin / 100.0


def effective_limits() -> dict:
    """Configured vs effective (after the safety margin) caps - for the
    metrics endpoint and the release checklist."""
    lim, f = get_limits(), effective_factor()
    return {"margin_pct": round((1 - f) * 100, 2), "global": {"configured": lim.global_tps,
            "effective": round(lim.global_tps * f, 2)},
            "channels": {c: {"configured": v, "effective": round(v * f, 2)} for c, v in lim.channel.items()}}


def reserve(channel: str) -> tuple[bool, float]:
    """One atomic reservation attempt. Returns (reserved, seconds): when
    reserved, seconds = how long to wait until the reserved slot; when not,
    seconds = suggested wait before trying again."""
    global _script_sha
    limits = get_limits()
    rate = limits.channel.get(channel)
    if not rate:
        raise RateLimiterUnavailable(f"no active TPS allocation for channel {channel}")
    factor = effective_factor()
    r = get_redis()
    args = [rate * factor, limits.global_tps * factor, MAX_AHEAD_SECONDS, KEY_TTL_SECONDS]
    try:
        if _script_sha is None:
            _script_sha = r.script_load(_RESERVE_SCRIPT)
        try:
            ok, secs = r.evalsha(_script_sha, 3, *_keys(channel), *args)
        except NoScriptError:
            # Redis restarted (or SCRIPT FLUSH): its script cache is empty.
            # redis-py raises NoScriptError("No matching script...") - the
            # message does not contain "NOSCRIPT", so match the type.
            _script_sha = r.script_load(_RESERVE_SCRIPT)
            ok, secs = r.evalsha(_script_sha, 3, *_keys(channel), *args)
    except RateLimiterUnavailable:
        raise
    except Exception as exc:
        raise RateLimiterUnavailable(f"redis unavailable: {type(exc).__name__}") from exc
    return bool(int(ok)), float(secs)


_stale_slots = 0  # slots given up because the caller woke too late (see acquire_blocking)
_stale_lock = threading.Lock()


def stale_slots_taken() -> int:
    """Returns and resets the number of stale slots discarded since the last call."""
    global _stale_slots
    with _stale_lock:
        n, _stale_slots = _stale_slots, 0
    return n


def acquire_blocking(channel: str, max_wait_seconds: float = 5.0, max_lateness_seconds: float | None = None) -> bool:
    """Reserves a slot and sleeps until it. Returns False if no slot could
    be reserved within max_wait_seconds (caller leaves the message
    unclaimed and retries). Raises RateLimiterUnavailable when Redis is
    down - the caller must fail closed.

    max_lateness_seconds: if the caller wakes later than this after its
    slot (CPU/GIL contention), the slot is discarded and a new one
    reserved. Sending on a stale slot would put it next to the following
    slots and push a 1-second window at the gateway above the cap (measured
    on staging: up to 146 against 140 under daytime host load). With a
    bound L, any 1-second window holds at most rate x (1 + L) + 1 sends.
    A discarded slot is lost capacity, never extra capacity."""
    global _stale_slots
    deadline = time.monotonic() + max_wait_seconds
    while True:
        reserved, secs = reserve(channel)
        if reserved:
            target = time.monotonic() + max(secs, 0.0)
            if secs > 0:
                time.sleep(secs)
            if max_lateness_seconds is None or time.monotonic() - target <= max_lateness_seconds:
                return True
            with _stale_lock:
                _stale_slots += 1
            if time.monotonic() >= deadline:
                return False
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(max(secs, 0.001), remaining))
