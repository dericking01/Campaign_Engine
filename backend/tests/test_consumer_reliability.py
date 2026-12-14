"""ReliableConsumer + dispatch offset handling (D-3, D-10) with fakes."""

import json

import pytest
from sqlalchemy.exc import OperationalError

from app.workers import runtime


class Msg:
    def __init__(self, topic, partition, offset, value):
        self._t, self._p, self._o = topic, partition, offset
        self._v = value if isinstance(value, bytes) else json.dumps(value).encode()

    def topic(self):
        return self._t

    def partition(self):
        return self._p

    def offset(self):
        return self._o

    def value(self):
        return self._v

    def key(self):
        return b"k"

    def error(self):
        return None


class FakeConsumer:
    def __init__(self):
        self.paused, self.resumed, self.seeks, self.commits = [], [], [], []

    def pause(self, tps):
        self.paused.extend(tps)

    def resume(self, tps):
        self.resumed.extend(tps)

    def poll(self, _t=0):
        return None

    def seek(self, tp):
        self.seeks.append((tp.topic, tp.partition, tp.offset))

    def commit(self, message=None, offsets=None, asynchronous=False):
        self.commits.append(offsets if offsets is not None else message.offset())


@pytest.fixture
def rc(monkeypatch):
    dlq = []
    monkeypatch.setattr(runtime, "publish", lambda topic, key, env: dlq.append((topic, env)))
    monkeypatch.setattr(runtime, "backoff_delay", lambda *a, **k: 0.0)
    monkeypatch.setattr(runtime.metrics, "incr", lambda *a, **k: None)

    def make(handler, max_attempts=3):
        c = runtime.ReliableConsumer.__new__(runtime.ReliableConsumer)
        c.worker_type, c.group_id, c.handler, c.max_attempts = "t", "g", handler, max_attempts
        c.dlq_topic_for = lambda t: f"{t}.dlq"
        c.hb = runtime.Heartbeat("t")
        c.hb.beat = lambda *a, **k: None
        c._revoked = set()
        c.consumer = FakeConsumer()
        return c

    make.dlq = dlq
    return make


def test_success_first_time(rc):
    seen = []
    c = rc(lambda ev, m: seen.append(ev["n"]))
    assert c._process(Msg("x", 0, 5, {"n": 1})) is True
    assert seen == [1] and not rc.dlq


def test_poison_is_dead_lettered_after_bounded_attempts(rc):
    calls = []

    def bad(ev, m):
        calls.append(1)
        raise KeyError("payload")

    c = rc(bad, max_attempts=3)
    assert c._process(Msg("campaign.analytics.events", 2, 7, {"n": 1})) is True  # resolved -> commit and move on
    assert len(calls) == 3
    topic, env = rc.dlq[0]
    assert topic == "campaign.analytics.events.dlq"
    assert env["source_offset"] == 7 and env["error_type"] == "KeyError" and env["attempts"] == 3


def test_infrastructure_errors_do_not_consume_poison_budget(rc):
    calls = []

    def flaky(ev, m):
        calls.append(1)
        if len(calls) <= 5:
            raise OperationalError("SELECT 1", {}, Exception("db down"))

    c = rc(flaky, max_attempts=2)
    assert c._process(Msg("x", 0, 1, {"n": 1})) is True
    assert len(calls) == 6 and not rc.dlq  # 5 outage retries, then success; never dead-lettered


def test_malformed_json_goes_straight_to_dlq(rc):
    c = rc(lambda ev, m: None)
    assert c._process(Msg("x", 0, 3, b"{not json")) is True
    assert rc.dlq and "raw" in rc.dlq[0][1]["event"]


def test_revoked_partition_abandons_retry_without_commit(rc):
    c = rc(None, max_attempts=10)

    def bad(ev, m):
        c._revoked.add(("x", 0))  # rebalance happens while we back off
        raise ValueError("boom")

    c.handler = bad
    assert c._process(Msg("x", 0, 9, {"n": 1})) is False  # caller must not commit


def test_infrastructure_classifier():
    from app.redis.ratelimit import RateLimiterUnavailable

    assert runtime.is_infrastructure_error(RateLimiterUnavailable("redis down"))
    assert runtime.is_infrastructure_error(OperationalError("x", {}, Exception()))
    assert not runtime.is_infrastructure_error(KeyError("x"))
    assert not runtime.is_infrastructure_error(ValueError("x"))


def test_backoff_bounded():
    for n in range(1, 30):
        assert 0 < runtime.backoff_delay(n, base=1, cap=30) <= 36
