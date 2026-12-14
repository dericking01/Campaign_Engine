"""Brute-force and OTP-abuse throttling for the auth endpoints (Phase 2 §13).

Fixed-window counters in Redis, shared by every API replica:

  login:id     failed password attempts per identifier (email/phone)
  login:ip     login attempts per client IP
  otp:user     OTP SMS requests per user (login 2FA, password change, reset)
  otp:verify   OTP verification attempts per client IP
  recovery:ip  forgot-password requests per client IP

Identifiers and IPs are stored hashed, never in clear.

Redis unavailable:
- anything that sends an SMS or checks an OTP fails closed (HTTP 503) - an
  attacker must not get unlimited code requests or guesses while Redis is
  down;
- password login falls back to an in-process limiter with the same limits
  (per API process, so effectively looser by the replica count) so a Redis
  outage does not lock every operator out of the portal.
"""

from __future__ import annotations

import contextlib
import hashlib
import threading
import time
from dataclasses import dataclass

import redis

from app.core.config import get_settings
from app.core.logging import get_logger
from app.observability import metrics
from app.redis.client import get_redis

logger = get_logger(component="auth_throttle")

_PREFIX = "auth:rl:"


class Throttled(Exception):
    def __init__(self, scope: str, retry_after: int):
        self.scope = scope
        self.retry_after = max(1, int(retry_after))
        super().__init__(f"{scope} throttled for {self.retry_after}s")


class ThrottleUnavailable(Exception):
    """Redis is down and this check must fail closed."""


@dataclass(frozen=True)
class Limit:
    scope: str
    max_count: int
    window_s: int


def limits() -> dict[str, Limit]:
    s = get_settings()
    spec = {
        "login:id": (s.login_max_failures_per_identifier, s.login_identifier_window_minutes),
        "login:ip": (s.login_max_attempts_per_ip, s.login_ip_window_minutes),
        "otp:user": (s.otp_max_requests_per_user, s.otp_request_window_minutes),
        "otp:verify": (s.otp_verify_max_per_ip, s.otp_verify_ip_window_minutes),
        "recovery:ip": (s.otp_verify_max_per_ip, s.otp_verify_ip_window_minutes),
    }
    return {k: Limit(k, n, minutes * 60) for k, (n, minutes) in spec.items()}


def _key(scope: str, subject: str) -> str:
    digest = hashlib.sha256(f"{scope}|{subject.strip().lower()}".encode()).hexdigest()[:32]
    return f"{_PREFIX}{scope}:{digest}"


# ---- in-process fallback (login only) ----------------------------------

_local_lock = threading.Lock()
_local: dict[str, tuple[int, float]] = {}  # key -> (count, window_end)


def _local_check(key: str, lim: Limit, *, consume: bool) -> None:
    now = time.monotonic()
    with _local_lock:
        if len(_local) > 50_000:  # bounded: drop expired windows
            for k in [k for k, (_, end) in _local.items() if end <= now]:
                _local.pop(k, None)
        count, end = _local.get(key, (0, now + lim.window_s))
        if end <= now:
            count, end = 0, now + lim.window_s
        if count >= lim.max_count:
            raise Throttled(lim.scope, end - now)
        if consume:
            _local[key] = (count + 1, end)


def _local_reset(key: str) -> None:
    with _local_lock:
        _local.pop(key, None)


# ---- Redis ---------------------------------------------------------------

_HIT = """
local c = redis.call('INCR', KEYS[1])
if c == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return {c, redis.call('TTL', KEYS[1])}
"""


def _redis_hit(key: str, lim: Limit) -> tuple[int, int]:
    c, ttl = get_redis().eval(_HIT, 1, key, lim.window_s)
    return int(c), int(ttl)


def _redis_peek(key: str) -> tuple[int, int]:
    r = get_redis()
    pipe = r.pipeline()
    pipe.get(key)
    pipe.ttl(key)
    raw, ttl = pipe.execute()
    return int(raw or 0), int(ttl)


def _blocked(scope: str, subject: str | None, retry_after: int) -> None:
    metrics.incr(f"auth_throttled_total:{scope}")
    logger.warning("auth.throttled", scope=scope)
    raise Throttled(scope, retry_after)


def hit(scope: str, subject: str | None, *, fail_closed: bool) -> None:
    """Counts one attempt; raises Throttled once the window's limit is
    exceeded. fail_closed=False uses the in-process limiter when Redis is
    down (login); True raises ThrottleUnavailable (OTP paths)."""
    if not subject:
        return
    lim = limits()[scope]
    key = _key(scope, subject)
    try:
        count, ttl = _redis_hit(key, lim)
    except redis.RedisError as exc:
        metrics.incr(f"auth_throttle_redis_errors_total:{scope}")
        if fail_closed:
            logger.error("auth.throttle_unavailable", scope=scope, error=type(exc).__name__)
            raise ThrottleUnavailable(scope) from exc
        _local_check(key, lim, consume=True)
        return
    if count > lim.max_count:
        _blocked(scope, subject, ttl if ttl > 0 else lim.window_s)


def check(scope: str, subject: str | None) -> None:
    """Raises Throttled if the subject is already over its limit, without
    counting (used for the per-identifier failure counter before the
    password is checked)."""
    if not subject:
        return
    lim = limits()[scope]
    key = _key(scope, subject)
    try:
        count, ttl = _redis_peek(key)
    except redis.RedisError:
        metrics.incr(f"auth_throttle_redis_errors_total:{scope}")
        _local_check(key, lim, consume=False)
        return
    if count >= lim.max_count:
        _blocked(scope, subject, ttl if ttl > 0 else lim.window_s)


def record_failure(scope: str, subject: str | None) -> None:
    """Counts a failure (not raising; the caller already answers 401)."""
    if not subject:
        return
    lim = limits()[scope]
    key = _key(scope, subject)
    try:
        _redis_hit(key, lim)
    except redis.RedisError:
        with contextlib.suppress(Throttled):
            _local_check(key, lim, consume=True)


def reset(scope: str, subject: str | None) -> None:
    if not subject:
        return
    key = _key(scope, subject)
    _local_reset(key)
    with contextlib.suppress(redis.RedisError):
        get_redis().delete(key)
