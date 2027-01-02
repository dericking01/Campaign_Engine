"""Fair dispatch (app.services.dispatch_feed) and safe concurrent run
initialisation (dispatch_service.queue_run_messages)."""

import threading
import time

import pytest
from sqlalchemy import text

from app.core.db import SessionLocal
from app.redis.locks import LockNotAcquired
from app.services import campaign_service as cs
from app.services import dispatch_feed as df
from app.services import dispatch_service as ds

from .conftest import feed
from .factory import fresh_projection, make_base, make_campaign, make_run, msisdn, run_status


def ready_run(db, n, *, start=0, name="b", channels=("SMS",)):
    fresh_projection(db)
    base_id, _ = make_base(db, {"Z1": [msisdn(start + i) for i in range(n)]}, name=f"itest-{name}")
    cid = make_campaign(db, base_id, {"Z1": n}, channels=channels, name=f"itest-{name}")
    rid = make_run(db, cid)
    cs.generate_audience(db, rid)
    return rid


def started(db, n, **kw):
    rid = ready_run(db, n, **kw)
    ds.queue_run_messages(db, rid)
    return rid


def per_run(published):
    out = {}
    for _topic, _key, cmd in published:
        out[cmd["campaign_run_id"]] = out.get(cmd["campaign_run_id"], 0) + 1
    return out


def consume(db, rid, n=None):
    """Simulates the dispatchers sending the run's released commands."""
    db.execute(text("""
        UPDATE campaign.messages m SET status = 'SENT' FROM campaign.dispatch_feeds f
        WHERE m.campaign_run_id = :r AND f.campaign_run_id = m.campaign_run_id AND f.channel = m.channel
          AND m.status = 'QUEUED' AND m.id <= f.cursor_id
          AND m.id IN (SELECT id FROM campaign.messages WHERE campaign_run_id = :r AND status = 'QUEUED'
                       ORDER BY id LIMIT COALESCE(CAST(:n AS int), 1000000000))
    """), {"r": rid, "n": n})
    db.commit()


# --- fairness -------------------------------------------------------------------


def test_starting_a_run_publishes_nothing_the_feeder_releases_bounded_windows(db, published):
    rid = started(db, 3000)
    assert not published and run_status(db, rid) == "RUNNING"
    feed(db)
    assert per_run(published) == {rid: df.MIN_CHANNEL_WINDOW}  # one window, not the whole run
    feed(db)
    assert per_run(published) == {rid: df.MIN_CHANNEL_WINDOW}  # nothing consumed: no more released


def test_two_runs_on_one_channel_share_it_and_a_finished_run_frees_its_share(db, published):
    a = started(db, 3000, start=0, name="a")
    b = started(db, 3000, start=10000, name="b")
    feed(db)
    half = df.MIN_CHANNEL_WINDOW // 2
    assert per_run(published) == {a: half, b: half}
    consume(db, a)                      # a's window is sent, b's not yet
    feed(db)
    assert per_run(published) == {a: 2 * half, b: half}
    consume(db, a)
    consume(db, b)
    feed(db)
    assert per_run(published) == {a: 3 * half, b: 2 * half}


def test_small_run_behind_a_large_one_gets_its_first_window_on_the_next_pass(db, published):
    big = started(db, 5000, start=0, name="big")
    feed(db)
    small = started(db, 40, start=20000, name="small")
    feed(db)
    assert per_run(published)[small] == 40  # released at once, behind at most one window of the big run
    st = df.read_state()["channels"]["SMS"]
    assert st["runs"][str(small)]["exhausted"] is True and st["runs_sharing"] == 2
    consume(db, small)
    consume(db, big)
    published.clear()
    feed(db)
    assert per_run(published) == {big: df.MIN_CHANNEL_WINDOW}  # the finished run's share went back to the big one


def test_channels_are_fed_independently(db, published):
    s = started(db, 1000, start=0, name="s", channels=("SMS",))
    i = started(db, 1000, start=5000, name="i", channels=("IVR",))
    feed(db)
    assert per_run(published) == {s: df.MIN_CHANNEL_WINDOW, i: df.MIN_CHANNEL_WINDOW}
    assert {t for t, _k, _c in published} == {"campaign.dispatch.sms", "campaign.dispatch.ivr"}


def test_paused_runs_are_not_fed_and_resume_releases_remaining_again(db, published):
    rid = started(db, 1000)
    feed(db)
    assert ds.pause_run(db, rid, reason="test")
    published.clear()
    feed(db)
    assert not published
    assert ds.resume_run(db, rid) == 1000  # nothing was sent: everything still queued
    feed(db)
    assert per_run(published) == {rid: df.MIN_CHANNEL_WINDOW}  # from the start again (duplicates are no-ops)


def test_nothing_is_released_while_sending_is_closed(db, published):
    started(db, 500)
    feed(db, sending_open=False)
    assert not published


def test_a_stale_feeder_cannot_move_a_cursor_back(db, published):
    rid = started(db, 1000)
    feed(db)
    f = df.Feed(run_id=rid, channel="SMS", cursor_id=0, released=0, exhausted=False)  # stale view
    assert df._release(db, f, 100) == 0
    cur = db.execute(text("SELECT cursor_id FROM campaign.dispatch_feeds WHERE campaign_run_id = :r"),
                     {"r": rid}).scalar()
    assert cur > 0


# --- concurrent initialisation ---------------------------------------------------


def test_the_same_run_is_never_initialised_twice_concurrently(db, published, monkeypatch):
    rid = ready_run(db, 200)
    real = ds._snapshot_subscriptions
    inside = threading.Event()

    def slow(session, run_id):
        inside.set()
        time.sleep(1.5)
        return real(session, run_id)

    monkeypatch.setattr(ds, "_snapshot_subscriptions", slow)
    results = {}

    def first():
        s = SessionLocal()
        try:
            results["first"] = ds.queue_run_messages(s, rid)
        finally:
            s.close()

    t = threading.Thread(target=first)
    t.start()
    assert inside.wait(10)
    s2 = SessionLocal()
    try:
        with pytest.raises(LockNotAcquired):
            ds.queue_run_messages(s2, rid)  # duplicate delivery while the first is still initialising
    finally:
        s2.close()
    t.join(20)
    assert results["first"] == 200 and run_status(db, rid) == "RUNNING"
    assert ds.queue_run_messages(db, rid) == 0  # redelivery afterwards: verifies only
    n = db.execute(text("SELECT count(*) FROM campaign.messages WHERE campaign_run_id = :r"), {"r": rid}).scalar()
    assert n == 200
    feeds = db.execute(text("SELECT count(*) FROM campaign.dispatch_feeds WHERE campaign_run_id = :r"),
                       {"r": rid}).scalar()
    assert feeds == 1


def test_initialisation_never_overwrites_a_run_cancelled_meanwhile(db, published, monkeypatch):
    rid = ready_run(db, 50)
    real = ds._snapshot_subscriptions

    def cancel_meanwhile(session, run_id):
        other = SessionLocal()
        try:
            assert ds.stop_run(other, run_id)
        finally:
            other.close()
        return real(session, run_id)

    monkeypatch.setattr(ds, "_snapshot_subscriptions", cancel_meanwhile)
    assert ds.queue_run_messages(db, rid) == 0
    assert run_status(db, rid) == "CANCELLED"
    n = db.execute(text("SELECT count(*) FROM campaign.messages WHERE campaign_run_id = :r"), {"r": rid}).scalar()
    assert n == 0  # the whole initialisation rolled back


def test_independent_runs_initialise_concurrently(db, published):
    rids = [ready_run(db, 300, start=10000 * i, name=f"c{i}") for i in range(3)]
    out = {}

    def init(rid):
        s = SessionLocal()
        try:
            out[rid] = ds.queue_run_messages(s, rid)
        finally:
            s.close()

    threads = [threading.Thread(target=init, args=(r,)) for r in rids]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert out == {r: 300 for r in rids}
    assert {run_status(db, r) for r in rids} == {"RUNNING"}
