"""ConcurrentConsumer commits a partition only past its leading finished records."""

from app.workers import runtime


class FakeConsumer:
    def __init__(self):
        self.commits = []

    def commit(self, offsets, asynchronous=False):
        self.commits.append(sorted((tp.topic, tp.partition, tp.offset) for tp in offsets))


def make():
    c = runtime.ConcurrentConsumer(worker_type="t", topics=["x"], group_id="g", handler=lambda e, m: None,
                                   concurrency=2, extra_config={"bootstrap.servers": "127.0.0.1:1"})
    c.consumer = FakeConsumer()
    return c


def test_commit_stops_at_the_first_record_still_in_progress():
    c = make()
    c._inflight = {("x", 0): {5: True, 6: False, 7: True}, ("x", 1): {3: True}}
    c._commit_ready()
    assert c.consumer.commits == [[("x", 0, 6), ("x", 1, 4)]]
    assert c._inflight[("x", 0)] == {6: False, 7: True}
    c._done(("x", 0), 6)
    c._commit_ready()
    assert c.consumer.commits[-1] == [("x", 0, 8)]
    assert c._busy_count() == 0


def test_a_revoked_partition_is_never_committed():
    c = make()
    c._inflight = {("x", 0): {1: True}}

    class P:
        topic, partition = "x", 0

    c._on_revoke(None, [P()])
    c._commit_ready()
    assert c.consumer.commits == []
    c._done(("x", 0), 1)  # a thread finishing after the revoke changes nothing
    assert ("x", 0) not in c._inflight
