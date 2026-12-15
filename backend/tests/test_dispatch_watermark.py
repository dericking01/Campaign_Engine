"""DispatchWatermark survives broker trouble and topic recreation (no Kafka needed)."""

from types import SimpleNamespace

from app.workers import retry_scheduler_worker as rsw


class FakeConsumer:
    def __init__(self, highs, committed, fail=False):
        self.highs, self.committed_offsets, self.fail, self.closed = highs, committed, fail, False

    def list_topics(self, topic, timeout):
        if self.fail:
            raise RuntimeError("timed out")
        return SimpleNamespace(topics={topic: SimpleNamespace(partitions={p: None for p in self.highs})})

    def get_watermark_offsets(self, tp, timeout):
        return 0, self.highs[tp.partition]

    def committed(self, tps, timeout):
        return [SimpleNamespace(partition=tp.partition, offset=self.committed_offsets.get(tp.partition, -1001))
                for tp in tps]

    def close(self):
        self.closed = True


def _wm(monkeypatch, clients):
    monkeypatch.setattr(rsw, "CHANNELS", ("SMS",))
    monkeypatch.setattr(rsw.metrics, "gauge", lambda *a, **k: None)
    monkeypatch.setattr(rsw.metrics, "incr", lambda *a, **k: None)
    made = []

    def client(c):
        made.append(clients.pop(0))
        return made[-1]
    wm = rsw.DispatchWatermark()
    monkeypatch.setattr(wm, "_client", client)
    return wm, made


def test_failing_client_is_replaced_and_recovery_continues(monkeypatch):
    bad = FakeConsumer({0: 10}, {}, fail=True)
    good = FakeConsumer({0: 10}, {0: 10})
    wm, made = _wm(monkeypatch, [bad, good])
    assert wm.tick() == {}          # failure: skipped, not raised
    assert bad.closed
    assert "SMS" in wm.tick()       # fresh client next tick
    assert made == [bad, good]


def test_topic_recreated_resets_snapshots(monkeypatch):
    c = FakeConsumer({0: 5000}, {0: 4000})
    wm, _ = _wm(monkeypatch, [c])
    assert wm.tick() == {}                      # backlog: nothing consumed through yet
    c.highs, c.committed_offsets = {0: 50}, {0: 50}   # volume lost: offsets restart low
    assert "SMS" in wm.tick()                   # old 5000 snapshot no longer blocks recovery
