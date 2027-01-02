"""Consumer watchdog: restarts after Kafka data loss, no false positives."""

from types import SimpleNamespace

from app.kafka import watchdog as wd


class FakeConsumer:
    def __init__(self, positions, highs):
        self.positions, self.highs = positions, highs

    def assignment(self):
        return [SimpleNamespace(topic="t", partition=p) for p in self.positions]

    def position(self, tps):
        return [SimpleNamespace(topic="t", partition=tp.partition, offset=self.positions[tp.partition]) for tp in tps]

    def get_watermark_offsets(self, tp, timeout, cached):
        return 0, self.highs[tp.partition]

    def committed(self, tps, timeout):
        c = getattr(self, "commits", {})
        return [SimpleNamespace(topic="t", partition=tp.partition, offset=c.get(tp.partition, -1001)) for tp in tps]


class FakeRedis:
    def __init__(self):
        self.n = 0

    def incr(self, _):
        self.n += 1
        return self.n

    def expire(self, *_):
        pass


def _wd(c, **kw):
    return wd.ConsumerWatchdog(c, "test", check_interval=0, redis_client=FakeRedis(), offsets_client=c, **kw)


def test_idle_consumer_never_triggers():
    w = _wd(FakeConsumer({0: 100, 1: 50}, {0: 100, 1: 50}), stall_seconds=0)
    assert w.diagnose() is None and w.diagnose() is None


def test_position_beyond_end_after_topic_recreation_triggers():
    w = _wd(FakeConsumer({0: 5000}, {0: 1200}))
    assert "beyond end" in w.diagnose()


def test_end_offset_regression_triggers():
    c = FakeConsumer({0: 900}, {0: 1000})
    w = _wd(c)
    assert w.diagnose() is None
    c.highs = {0: 10}
    c.positions = {0: -1001}
    assert "went backwards" in w.diagnose()


def test_lag_without_progress_triggers_only_when_not_paused(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(wd.time, "monotonic", lambda: t[0])
    w = _wd(FakeConsumer({0: 10}, {0: 500}), stall_seconds=600)
    assert w.diagnose() is None                       # lag first seen
    t[0] += 700
    assert w.diagnose(paused=True) is None            # deliberate pause: never
    assert w.diagnose() is None                       # lag clock restarted by the pause
    t[0] += 700
    assert "no record received" in w.diagnose()
    w.progressed()
    assert w.diagnose() is None


def test_restart_budget_bounds_loops(monkeypatch):
    monkeypatch.setattr(wd.metrics, "incr", lambda *a, **k: None)
    monkeypatch.setattr(wd.metrics, "gauge", lambda *a, **k: None)
    w = _wd(FakeConsumer({0: 5000}, {0: 1}))
    reasons = [w.check() for _ in range(5)]
    assert sum(r is not None for r in reasons) == wd.RESTART_BUDGET


def test_idle_consumer_without_fetch_position_is_not_stalled():
    """Production false positive (2026-12-28): partitions with history but
    nothing received since start have OFFSET_INVALID positions; the whole
    history used to count as lag and idle workers were restarted."""
    c = FakeConsumer({0: -1001, 1: -1001}, {0: 500, 1: 80})
    c.commits = {0: 500}  # partition 1: never committed by this group
    w = _wd(c, stall_seconds=0)
    assert w.diagnose() is None and w.diagnose() is None


def test_committed_offset_behind_end_still_detects_a_stall():
    c = FakeConsumer({0: -1001}, {0: 500})
    c.commits = {0: 400}
    w = _wd(c, stall_seconds=0)
    assert w.diagnose() and "lag 100" in w.diagnose()
