"""Dispatch worker offset handling (D-3): a later success never commits past an earlier unresolved record."""

import json

from tests.test_consumer_reliability import FakeConsumer, Msg



def test_dispatch_commit_stops_at_first_unresolved(monkeypatch):
    from app.workers import dispatch_worker as dw

    w = dw.DispatchWorker.__new__(dw.DispatchWorker)
    w.consumer = FakeConsumer()
    recs = [
        dw.Record(Msg("d", 0, 10, {}), {}, resolved=True),
        dw.Record(Msg("d", 0, 11, {}), {}, resolved=False),  # e.g. Redis down before claim
        dw.Record(Msg("d", 0, 12, {}), {}, resolved=True),  # later success must not move the commit past 11
        dw.Record(Msg("d", 1, 40, {}), {}, resolved=True),
        dw.Record(Msg("d", 1, 41, {}), {}, resolved=True),
        dw.Record(Msg("d", 2, 7, {}), {}, resolved=False),
    ]
    assert w.commit_and_rewind(recs) is True
    committed = {(tp.partition, tp.offset) for tp in w.consumer.commits[0]}
    assert committed == {(0, 11), (1, 42)}  # partition 2: nothing committable
    assert set(w.consumer.seeks) == {("d", 0, 11), ("d", 2, 7)}


def test_dispatch_all_resolved_commits_everything():
    from app.workers import dispatch_worker as dw

    w = dw.DispatchWorker.__new__(dw.DispatchWorker)
    w.consumer = FakeConsumer()
    recs = [dw.Record(Msg("d", 3, o, {}), {}, resolved=True) for o in (5, 6, 7)]
    assert w.commit_and_rewind(recs) is False
    assert [(tp.partition, tp.offset) for tp in w.consumer.commits[0]] == [(3, 8)]
    assert not w.consumer.seeks


def test_dispatch_parses_bare_and_outbox_commands():
    from app.workers.dispatch_worker import parse_command

    bare = {"message_id": 1, "campaign_run_id": 2, "text": "x"}
    assert parse_command(json.dumps(bare).encode()) == bare
    env = {"event_id": 9, "event_type": "dispatch.command", "payload": bare}
    assert parse_command(json.dumps(env).encode()) == bare
    assert parse_command(b"garbage") is None
    assert parse_command(json.dumps({"x": 1}).encode()) is None
