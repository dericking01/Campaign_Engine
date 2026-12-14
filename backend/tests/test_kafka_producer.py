"""Producer delivery confirmation (D-5) with a fake librdkafka producer."""

from app.kafka import producer as p


class FakeProducer:
    """Delivers per a plan: 'ok' -> success callback, 'err' -> error callback,
    'lost' -> never reports (flush times out)."""

    def __init__(self, plan):
        self.plan = list(plan)
        self.pending = []
        self.produced = 0

    def produce(self, topic, key, value, on_delivery):
        outcome = self.plan[self.produced]
        self.produced += 1
        if outcome != "lost":
            self.pending.append((outcome, on_delivery))

    def poll(self, _t=0):
        self._serve()
        return 0

    def flush(self, _t=0):
        self._serve()
        return sum(1 for o in self.plan if o == "lost")

    def _serve(self):
        while self.pending:
            outcome, cb = self.pending.pop(0)
            cb(None if outcome == "ok" else "KafkaError{BROKER_NOT_AVAILABLE}", None)


def recs(n):
    return [("t", str(i), {"i": i}) for i in range(n)]


def test_all_acked():
    r = p.produce_batch(recs(3), producer=FakeProducer(["ok"] * 3))
    assert r.ok and sorted(r.acked) == [0, 1, 2] and not r.failed


def test_partial_batch_reports_failed_and_unreported():
    r = p.produce_batch(recs(4), producer=FakeProducer(["ok", "err", "lost", "ok"]))
    assert not r.ok
    assert sorted(r.acked) == [0, 3]
    assert set(r.failed) == {1, 2}  # error callback + never reported before flush timeout


def test_publish_batch_raises_unless_every_record_acked(monkeypatch):
    monkeypatch.setattr(p, "get_producer", lambda: FakeProducer(["ok", "err"]))
    try:
        p.publish_batch(recs(2))
    except p.PublishError as e:
        assert e.failed == [1]
    else:
        raise AssertionError("expected PublishError")


def test_producer_config_is_idempotent_acks_all():
    cfg = p.producer_config()
    assert cfg["acks"] == "all" and cfg["enable.idempotence"] is True
    assert p.FLUSH_TIMEOUT_S > cfg["message.timeout.ms"] / 1000
