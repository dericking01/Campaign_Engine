"""Dispatch claim/outcome/recovery and run lifecycle against real Postgres."""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text

from app.core.db import SessionLocal
from app.gateways.kannel import DispatchOutcome as O
from app.gateways.kannel import GatewayDetail as D
from app.gateways.kannel import KannelResult
from app.services import campaign_service as cs
from app.services import dispatch_service as ds

from .conftest import feed
from app.services import eligibility_service as elig
from app.services import recovery_service as rec

from .factory import (add_cooldown, add_dnd, add_subscribed, fresh_projection, make_base, make_campaign, make_run,
                      msisdn, run_status, statuses)


def result(outcome, detail):
    return KannelResult(outcome=outcome, kannel_port=13013, http_status=202 if outcome is O.SENT else None,
                        response_body="0: Accepted for delivery" if outcome is O.SENT else "x", detail=detail,
                        latency_ms=5)


SENT = result(O.SENT, D.ACCEPTED)
TRANSIENT = result(O.FAILED_TRANSIENT, D.NOT_TRANSMITTED)
AMBIG = result(O.FAILED_UNCONFIRMED, D.AMBIGUOUS_TIMEOUT)
PERM = result(O.FAILED_PERMANENT, D.REJECTED_PERMANENT)


def started_run(db, published, n=10, channels=("SMS",), **kw):
    fresh_projection(db)
    base_id, _ = make_base(db, {"Z1": [msisdn(i) for i in range(n)]})
    cid = make_campaign(db, base_id, {"Z1": n}, channels=channels, **kw)
    rid = make_run(db, cid)
    cs.generate_audience(db, rid)
    ds.queue_run_messages(db, rid)
    feed(db)
    return rid


def message_ids(db, rid, status="QUEUED"):
    return [r.id for r in db.execute(
        text("SELECT id FROM campaign.messages WHERE campaign_run_id = :r AND status = :s ORDER BY id"),
        {"r": rid, "s": status}).all()]


def outcome(db, claim, res, rid, staff=False):
    return ds.record_outcome(db, claim=claim, channel="SMS", result=res, cooldown_category=None, cooldown_days=7,
                             is_staff=staff)


# --- claims ---------------------------------------------------------------------


def test_claim_is_committed_and_exclusive_under_race(db, published):
    rid = started_run(db, published, n=1)
    mid = message_ids(db, rid)[0]
    barrier = threading.Barrier(12)

    def claim(i):
        s = SessionLocal()
        try:
            barrier.wait()
            return ds.claim_message(s, message_id=mid, campaign_run_id=rid, worker_id=f"w{i}")
        finally:
            s.close()

    with ThreadPoolExecutor(12) as ex:
        claims = [c for c in ex.map(claim, range(12)) if c]
    assert len(claims) == 1
    # Durable before the gateway call: another session already sees it.
    other = SessionLocal()
    row = other.execute(text("SELECT status, claim_token, claimed_by, claimed_at FROM campaign.messages "
                             "WHERE id = :m AND campaign_run_id = :r"), {"m": mid, "r": rid}).one()
    other.close()
    assert row.status == "SUBMITTING" and str(row.claim_token) == claims[0].claim_token and row.claimed_at
    uuid.UUID(claims[0].claim_token)


def test_duplicate_command_after_send_is_noop(db, published):
    rid = started_run(db, published, n=1)
    mid = message_ids(db, rid)[0]
    c = ds.claim_message(db, message_id=mid, campaign_run_id=rid, worker_id="w")
    assert outcome(db, c, SENT, rid) == "SENT"
    assert ds.claim_message(db, message_id=mid, campaign_run_id=rid, worker_id="w2") is None


def test_outcome_replay_is_idempotent_and_cooldown_written_once(db, published):
    rid = started_run(db, published, n=1)
    mid = message_ids(db, rid)[0]
    c = ds.claim_message(db, message_id=mid, campaign_run_id=rid, worker_id="w")
    assert outcome(db, c, SENT, rid) == "SENT"
    cd1 = db.execute(text("SELECT cooldown_until, last_campaign_run_id, campaign_category FROM campaign.cooldown_state")).all()
    assert len(cd1) == 1 and cd1[0].last_campaign_run_id == rid and cd1[0].campaign_category == "GENERAL"
    assert outcome(db, c, SENT, rid) is None  # replay: stale, ignored
    cd2 = db.execute(text("SELECT cooldown_until FROM campaign.cooldown_state")).all()
    assert cd2[0].cooldown_until == cd1[0].cooldown_until
    details = [r.outcome_detail for r in db.execute(text(
        "SELECT outcome_detail FROM campaign.message_attempts ORDER BY id")).all()]
    assert details == ["ACCEPTED", "STALE_ACCEPTED"]


def test_crash_after_claim_is_resolved_unconfirmed_and_late_outcome_cannot_override(db, published):
    rid = started_run(db, published, n=2)
    m1, m2 = message_ids(db, rid)
    c1 = ds.claim_message(db, message_id=m1, campaign_run_id=rid, worker_id="crashed")
    db.execute(text("UPDATE campaign.messages SET claimed_at = now() - interval '10 minutes' WHERE id = :m"), {"m": m1})
    db.commit()
    assert rec.expire_stale_claims(db, expiry_seconds=120) == 1
    st = statuses(db, rid)
    assert st[f"{msisdn(0)}:SMS"] == "FAILED_UNCONFIRMED" and st[f"{msisdn(1)}:SMS"] == "QUEUED"  # never QUEUED again
    # conservative cooldown + audit row + completion event
    assert db.execute(text("SELECT count(*) FROM campaign.cooldown_state WHERE customer_msisdn = :m"),
                      {"m": msisdn(0)}).scalar() == 1
    assert db.execute(text("SELECT outcome, outcome_detail FROM campaign.message_attempts")).one() == ("AMBIGUOUS", "CLAIM_EXPIRED")
    assert outcome(db, c1, SENT, rid) is None  # the slow worker finally answers: recovery decision stands
    assert statuses(db, rid)[f"{msisdn(0)}:SMS"] == "FAILED_UNCONFIRMED"
    assert rec.expire_stale_claims(db, expiry_seconds=120) == 0  # idempotent


def test_ambiguous_outcome_is_never_retried(db, published):
    rid = started_run(db, published, n=1)
    mid = message_ids(db, rid)[0]
    c = ds.claim_message(db, message_id=mid, campaign_run_id=rid, worker_id="w")
    assert outcome(db, c, AMBIG, rid) == "FAILED_UNCONFIRMED"
    db.execute(text("UPDATE campaign.messages SET next_attempt_at = now() - interval '1 hour'"))
    db.commit()
    assert rec.retry_due_messages(db) == 0
    assert statuses(db, rid)[f"{msisdn(0)}:SMS"] == "FAILED_UNCONFIRMED"


def test_transient_retry_via_outbox_then_exhaustion_to_dead(db, published):
    rid = started_run(db, published, n=1)  # SMS max_attempts = 3 (conftest)
    mid = message_ids(db, rid)[0]
    for attempt in (1, 2, 3):
        c = ds.claim_message(db, message_id=mid, campaign_run_id=rid, worker_id="w")
        assert c.attempt_number == attempt
        status = outcome(db, c, TRANSIENT, rid)
        if attempt < 3:
            assert status == "RETRYING"
            assert rec.retry_due_messages(db) == 0  # not due yet
            db.execute(text("UPDATE campaign.messages SET next_attempt_at = now() - interval '1 second'"))
            db.commit()
            assert rec.retry_due_messages(db) == 1
            assert rec.retry_due_messages(db) == 0  # never two effective retries
        else:
            assert status == "DEAD"
    cmds = db.execute(text("SELECT count(*) FROM campaign.events WHERE event_type = 'dispatch.command'")).scalar()
    dlq = db.execute(text("SELECT count(*) FROM campaign.events WHERE kafka_topic = 'campaign.dispatch.sms.dlq'")).scalar()
    assert cmds == 2 and dlq == 1


def test_retry_waits_while_paused_and_resumes(db, published):
    rid = started_run(db, published, n=1)
    mid = message_ids(db, rid)[0]
    c = ds.claim_message(db, message_id=mid, campaign_run_id=rid, worker_id="w")
    outcome(db, c, TRANSIENT, rid)
    db.execute(text("UPDATE campaign.messages SET next_attempt_at = now() - interval '1 second'"))
    db.commit()
    assert ds.pause_run(db, rid, reason="test")
    assert rec.retry_due_messages(db) == 0
    assert ds.claim_message(db, message_id=mid, campaign_run_id=rid, worker_id="w") is None
    assert ds.resume_run(db, rid) == 0
    assert rec.retry_due_messages(db) == 1


# --- eligibility at start / pre-submission --------------------------------------------


def test_run_start_suppresses_newly_ineligible_with_reasons(db, published):
    fresh_projection(db)
    nums = [msisdn(i) for i in range(6)]
    base_id, _ = make_base(db, {"Z1": nums})
    cid = make_campaign(db, base_id, {"Z1": 6})
    rid = make_run(db, cid)
    cs.generate_audience(db, rid)
    add_dnd(db, [nums[0]])
    add_subscribed(db, [nums[1]])
    add_cooldown(db, [nums[2]])
    add_dnd(db, [nums[3]], active=False)  # inactive DND does not suppress
    ds.queue_run_messages(db, rid)
    rows = {r.customer_msisdn: (r.status, r.suppression_reason) for r in db.execute(text(
        "SELECT customer_msisdn, status, suppression_reason FROM campaign.messages")).all()}
    assert rows[nums[0]] == ("SUPPRESSED", "DND")
    assert rows[nums[1]] == ("SUPPRESSED", "ALREADY_SUBSCRIBED")
    assert rows[nums[2]] == ("SUPPRESSED", "COOLDOWN")
    assert {rows[n][0] for n in nums[3:]} == {"QUEUED"}
    assert not published  # starting queues; the feeder publishes
    feed(db)
    assert len(published) == 3  # no commands for suppressed messages


def test_pre_submission_check_reasons_and_same_run_cooldown_exemption(db, published):
    rid = started_run(db, published, n=4, channels=("SMS", "IVR"))
    nums = [msisdn(i) for i in range(4)]
    add_dnd(db, [nums[0]])
    add_subscribed(db, [nums[1]])
    add_cooldown(db, [nums[2]])  # other run's cooldown
    add_cooldown(db, [nums[3]], run_id=rid)  # this run's own SMS acceptance: must not block its IVR
    ids = [r.id for r in db.execute(text("SELECT id FROM campaign.messages WHERE channel = 'IVR'")).all()]
    cands = {c.customer_msisdn: c.reason for c in elig.load_dispatch_candidates(db, rid, ids)}
    assert cands == {nums[0]: "DND", nums[1]: "ALREADY_SUBSCRIBED", nums[2]: "COOLDOWN", nums[3]: None}


def test_staff_copies_bypass_eligibility_and_get_no_cooldown(db, published):
    fresh_projection(db)
    staff = msisdn(900)
    db.execute(text("INSERT INTO campaign.staff_contacts (name, msisdn) VALUES ('ops', :m)"), {"m": staff})
    db.commit()
    add_dnd(db, [staff])
    base_id, _ = make_base(db, {"Z1": [msisdn(1)]})
    cid = make_campaign(db, base_id, {"Z1": 1}, staff=True)
    rid = make_run(db, cid)
    cs.generate_audience(db, rid)
    ds.queue_run_messages(db, rid)
    st = statuses(db, rid)
    assert st[f"{staff}:SMS"] == "QUEUED"
    mid = db.execute(text("SELECT id FROM campaign.messages WHERE customer_msisdn = :m"), {"m": staff}).scalar()
    c = ds.claim_message(db, message_id=mid, campaign_run_id=rid, worker_id="w")
    assert outcome(db, c, SENT, rid, staff=True) == "SENT"
    assert db.execute(text("SELECT count(*) FROM campaign.cooldown_state WHERE customer_msisdn = :m"),
                      {"m": staff}).scalar() == 0


def test_stale_projection_fails_closed_everywhere(db, published):
    fresh_projection(db, hours_ago=1000)
    base_id, _ = make_base(db, {"Z1": [msisdn(1)]})
    cid = make_campaign(db, base_id, {"Z1": 1})
    rid = make_run(db, cid)
    cs.generate_audience(db, rid)
    assert run_status(db, rid) == "FAILED"
    reason = db.execute(text("SELECT status_reason FROM campaign.campaign_runs WHERE id = :r"), {"r": rid}).scalar()
    assert "projection stale" in reason
    # Campaigns that exclude nothing do not depend on the projection.
    cid2 = make_campaign(db, base_id, {"Z1": 1}, excluded=(), name="no-exclusion")
    rid2 = make_run(db, cid2)
    cs.generate_audience(db, rid2)
    assert run_status(db, rid2) == "READY"


# --- completion -------------------------------------------------------------------------


def test_zero_eligible_run_completes(db, published):
    fresh_projection(db)
    nums = [msisdn(i) for i in range(3)]
    base_id, _ = make_base(db, {"Z1": nums})
    add_dnd(db, nums)
    cid = make_campaign(db, base_id, {"Z1": 3})
    rid = make_run(db, cid)
    cs.generate_audience(db, rid)
    assert db.execute(text("SELECT count(*) FROM campaign.audience_members")).scalar() == 0
    ds.queue_run_messages(db, rid)
    assert run_status(db, rid) == "COMPLETED"
    assert db.execute(text("SELECT count(*) FROM campaign.events WHERE event_type = 'run.completed'")).scalar() == 1


def test_fully_suppressed_run_completes(db, published):
    fresh_projection(db)
    nums = [msisdn(i) for i in range(3)]
    base_id, _ = make_base(db, {"Z1": nums})
    cid = make_campaign(db, base_id, {"Z1": 3})
    rid = make_run(db, cid)
    cs.generate_audience(db, rid)
    add_dnd(db, nums)
    ds.queue_run_messages(db, rid)
    assert run_status(db, rid) == "COMPLETED"
    stats = db.execute(text("SELECT stats FROM campaign.campaign_runs WHERE id = :r"), {"r": rid}).scalar()
    assert stats["message_status_counts"] == {"SUPPRESSED": 3} and stats["reconciled"] is True


def test_pending_retry_and_inflight_block_completion(db, published):
    rid = started_run(db, published, n=3)
    m1, m2, m3 = message_ids(db, rid)
    outcome(db, ds.claim_message(db, message_id=m1, campaign_run_id=rid, worker_id="w"), SENT, rid)
    outcome(db, ds.claim_message(db, message_id=m2, campaign_run_id=rid, worker_id="w"), TRANSIENT, rid)
    c3 = ds.claim_message(db, message_id=m3, campaign_run_id=rid, worker_id="w")  # in flight
    assert not ds.check_and_complete_run(db, rid)
    outcome(db, c3, PERM, rid)
    assert not ds.check_and_complete_run(db, rid)  # RETRYING still pending
    db.execute(text("UPDATE campaign.messages SET next_attempt_at = now() - interval '1 s'"))
    db.commit()
    rec.retry_due_messages(db)
    outcome(db, ds.claim_message(db, message_id=m2, campaign_run_id=rid, worker_id="w"), SENT, rid)
    assert ds.check_and_complete_run(db, rid)
    assert not ds.check_and_complete_run(db, rid)  # idempotent
    stats = db.execute(text("SELECT stats FROM campaign.campaign_runs WHERE id = :r"), {"r": rid}).scalar()
    assert stats["message_status_counts"] == {"SENT": 2, "DEAD": 1} and stats["messages_total"] == 3


def test_stop_cancels_unsent_lets_inflight_finish_and_releases_rotation(db, published):
    rid = started_run(db, published, n=3)
    m1, m2, m3 = message_ids(db, rid)
    outcome(db, ds.claim_message(db, message_id=m1, campaign_run_id=rid, worker_id="w"), SENT, rid)
    c2 = ds.claim_message(db, message_id=m2, campaign_run_id=rid, worker_id="w")  # in flight at stop time
    assert ds.stop_run(db, rid)
    assert rec.sweep_runs(db)["finalized"] == 0  # waits for the in-flight request
    assert outcome(db, c2, SENT, rid) == "SENT"  # real outcome still recorded after stop
    assert rec.sweep_runs(db)["finalized"] == 1
    st = statuses(db, rid)
    assert sorted(st.values()) == ["CANCELLED", "SENT", "SENT"]
    states = dict(db.execute(text("SELECT customer_msisdn, state FROM campaign.rotation_members")).all())
    assert sorted(states.values()) == ["CONTACTED", "CONTACTED", "RELEASED"]


def test_stranded_queued_republished_only_after_watermark(db, published):
    import datetime as dt

    started_run(db, published, n=2)
    db.execute(text("UPDATE campaign.messages SET updated_at = now() - interval '2 hours'"))
    db.execute(text("UPDATE campaign.campaign_runs SET dispatch_published_at = now() - interval '2 hours'"))
    # released by the feeder 2 h ago
    db.execute(text("""UPDATE campaign.dispatch_feeds SET checkpoints = jsonb_build_array(jsonb_build_array(
                           EXTRACT(EPOCH FROM now() - interval '2 hours')::float8, cursor_id))"""))
    db.commit()
    long_ago = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=3)  # watermark before they were queued
    assert rec.republish_stranded(db, consumed_before={"SMS": long_ago}) == 0  # backlog, not stranded
    now = dt.datetime.now(dt.timezone.utc)
    assert rec.republish_stranded(db, consumed_before={"SMS": now}) == 2
    assert rec.republish_stranded(db, consumed_before={"SMS": now}) == 0  # updated_at moved: not again immediately
    assert db.execute(text("SELECT count(*) FROM campaign.events WHERE event_type='dispatch.command'")).scalar() == 2


def test_no_rate_limit_slot_after_claim_releases_to_queued(db, published, monkeypatch):
    """The slot is taken after the claim; if none comes in time (or Redis
    fails) the never-sent claim is released, attempt not counted."""
    import pytest

    from app.redis.ratelimit import RateLimiterUnavailable
    from app.workers import dispatch_worker as dw

    rid = started_run(db, published, n=2)
    mids = message_ids(db, rid)
    cands = {c.message_id: c for c in elig.load_dispatch_candidates(db, rid, mids)}
    sent = []
    monkeypatch.setattr(ds, "submit_claimed", lambda *a, **k: sent.append(a))

    monkeypatch.setattr(dw, "acquire_blocking", lambda *a, **k: False)
    rec1 = dw.Record(msg=None, command={"message_id": mids[0], "campaign_run_id": rid})
    dw.submit_one(rec1, cands[mids[0]])
    assert rec1.resolved is False and not sent

    def down(*a, **k):
        raise RateLimiterUnavailable("redis down")
    monkeypatch.setattr(dw, "acquire_blocking", down)
    rec2 = dw.Record(msg=None, command={"message_id": mids[1], "campaign_run_id": rid})
    with pytest.raises(RateLimiterUnavailable):
        dw.submit_one(rec2, cands[mids[1]])
    assert rec2.resolved is False and not sent

    rows = db.execute(text("SELECT status, attempt_count, claim_token FROM campaign.messages "
                           "WHERE campaign_run_id = :r"), {"r": rid}).all()
    assert all(r.status == "QUEUED" and r.attempt_count == 0 and r.claim_token is None for r in rows)
