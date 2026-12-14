"""Shared Redis limiter against real staging Redis (DB 9)."""

import os
import threading
import time
from collections import Counter

import pytest
from sqlalchemy import text

from app.redis import ratelimit as rl

# --- rate limiter ---------------------------------------------------------------


@pytest.fixture
def limits():
    rl.set_limits_for_tests({"SMS": 40, "IVR": 20, "DOCTOR": 10}, global_tps=50)
    yield
    rl._limits = None


def hammer(channel, seconds, threads, stamps):
    stop = time.monotonic() + seconds

    def work():
        while time.monotonic() < stop:
            if rl.acquire_blocking(channel, max_wait_seconds=1.0):
                stamps.append((channel, time.time()))

    ts = [threading.Thread(target=work) for _ in range(threads)]
    for t in ts:
        t.start()
    return ts


def per_second(stamps, channel=None):
    c = Counter(int(t) for ch, t in stamps if channel in (None, ch))
    secs = sorted(c)[1:-1]  # drop partial first/last second
    return [c[s] for s in secs]


def test_channel_rate_is_paced_capped_and_fully_used(limits):
    stamps = []
    for t in hammer("SMS", 4.0, 8, stamps):
        t.join()
    counts = per_second(stamps)
    assert counts and max(counts) <= 40 + 1  # +1: slot vs. wall-clock jitter of the caller
    assert sum(counts) / len(counts) >= 40 * 0.95  # no capacity lost to polling/jitter


def test_global_ceiling_holds_across_channels(limits):
    stamps = []
    threads = hammer("SMS", 4.0, 6, stamps) + hammer("IVR", 4.0, 4, stamps) + hammer("DOCTOR", 4.0, 3, stamps)
    for t in threads:
        t.join()
    total = per_second(stamps)
    assert max(total) <= 50 + 1
    assert max(per_second(stamps, "IVR")) <= 20 + 1 and max(per_second(stamps, "DOCTOR")) <= 10 + 1


def test_no_burst_after_idle(limits):
    time.sleep(1.5)
    t0 = time.monotonic()
    for _ in range(10):
        assert rl.acquire_blocking("DOCTOR", max_wait_seconds=5)
    # 10 slots at 10/s cannot complete in much less than ~0.9 s, even after idling.
    assert time.monotonic() - t0 >= 0.85


def test_fails_closed_when_redis_unavailable(limits, monkeypatch):
    import redis

    dead = redis.Redis(host=os.environ["REDIS_HOST"], port=1, socket_connect_timeout=0.5, socket_timeout=0.5)
    monkeypatch.setattr(rl, "get_redis", lambda: dead)
    monkeypatch.setattr(rl, "_script_sha", None)
    with pytest.raises(rl.RateLimiterUnavailable):
        rl.acquire_blocking("SMS", max_wait_seconds=1)


def test_limits_come_from_channel_configs(db):
    rl._limits = None
    db.execute(text("UPDATE campaign.channel_configs SET tps_allocation = 33 WHERE channel = 'SMS'"))
    db.commit()
    try:
        lim = rl.get_limits(force=True)
        assert lim.channel["SMS"] == 33 and lim.global_tps == rl.settings.global_tps_limit
    finally:
        db.execute(text("UPDATE campaign.channel_configs SET tps_allocation = 140 WHERE channel = 'SMS'"))
        db.commit()
        rl._limits = None
