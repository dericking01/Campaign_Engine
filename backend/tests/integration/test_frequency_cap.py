"""Mandatory global frequency cap (2 campaign contacts / MSISDN / rolling
168 h) against real Postgres: concurrency, retries, ambiguity, recovery,
reconciliation, expiry, legacy holds, staff exemption, and the audience
and prefilter checks."""

import threading

from sqlalchemy import text

from app.core.db import SessionLocal
from app.services import campaign_service as cs
from app.services import dispatch_service as ds
from app.services import eligibility_service as elig
from app.services import frequency_service as freq
from app.services import recovery_service as rec

from .factory import fresh_projection, make_base, make_campaign, make_run, msisdn
from .test_dispatch_lifecycle import AMBIG, PERM, SENT, TRANSIENT, outcome

ONE = msisdn(1)


def _run_for(db, number, i, *, channels=("SMS",), n_extra=0, product=None):
    """An independent started run (own base, own campaign, own product) that
    targets ``number``; cooldown off so only the frequency cap applies."""
    members = [number] + [msisdn(1000 * (i + 1) + k) for k in range(n_extra)]
    db.execute(text("INSERT INTO campaign.customer_products (code, label, is_active, plan_code_pattern) "
                    "VALUES (:c, :c, true, :p) ON CONFLICT (code) DO NOTHING"),
               {"c": product or f"PRODUCT_{i}", "p": f"ITEST{i}%"})
    db.commit()
    base_id, _ = make_base(db, {"Z1": members}, name=f"freq-base-{i}")
    cid = make_campaign(db, base_id, {"Z1": len(members)}, channels=channels, cooldown_days=0,
                        excluded=(product or f"PRODUCT_{i}",), name=f"freq-campaign-{i}", category=f"CAT_{i}")
    fresh_projection(db, product or f"PRODUCT_{i}")
    rid = make_run(db, cid, day=i)
    cs.generate_audience(db, rid)
    ds.queue_run_messages(db, rid)
    return rid


def _mid(db, rid, number=ONE, status="QUEUED"):
    return db.execute(text("SELECT id FROM campaign.messages WHERE campaign_run_id = :r AND customer_msisdn = :m "
                           "AND status = :s ORDER BY id LIMIT 1"), {"r": rid, "m": number, "s": status}).scalar()


def _active(db, number=ONE):
    db.rollback()
    return freq.active_contacts(db, number)


def _msg(db, rid, number=ONE):
    db.rollback()
    return db.execute(text("SELECT status, suppression_reason FROM campaign.messages WHERE campaign_run_id = :r "
                           "AND customer_msisdn = :m"), {"r": rid, "m": number}).one()


def test_concurrent_campaigns_across_products_never_exceed_two(db, published):
    runs = [_run_for(db, ONE, i) for i in range(5)]
    mids = [_mid(db, r) for r in runs]
    barrier = threading.Barrier(len(runs))
    claims = [None] * len(runs)

    def go(i):
        s = SessionLocal()
        try:
            barrier.wait()
            claims[i] = ds.claim_message(s, message_id=mids[i], campaign_run_id=runs[i], worker_id=f"w{i}")
            if claims[i]:
                outcome(s, claims[i], SENT, runs[i])
        finally:
            s.close()

    threads = [threading.Thread(target=go, args=(i,)) for i in range(len(runs))]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(c is not None for c in claims) == 2
    states = [_msg(db, r) for r in runs]
    assert sorted(s.status for s in states) == ["SENT", "SENT", "SUPPRESSED", "SUPPRESSED", "SUPPRESSED"]
    assert all(s.suppression_reason == "FREQUENCY_CAP" for s in states if s.status == "SUPPRESSED")
    assert _active(db) == 2


def test_multichannel_messages_count_individually(db, published):
    rid = _run_for(db, ONE, 0, channels=("SMS", "IVR", "DOCTOR"))
    ids = [r.id for r in db.execute(text("SELECT id FROM campaign.messages WHERE campaign_run_id = :r ORDER BY id"),
                                    {"r": rid}).all()]
    got = [ds.claim_message(db, message_id=m, campaign_run_id=rid, worker_id="w") for m in ids]
    assert sum(c is not None for c in got) == 2
    for c in got:
        if c:
            outcome(db, c, SENT, rid)
    assert _active(db) == 2


def test_transient_retry_and_permanent_rejection_release_the_reservation(db, published):
    r1, r2, r3 = (_run_for(db, ONE, i) for i in range(3))
    c = ds.claim_message(db, message_id=_mid(db, r1), campaign_run_id=r1, worker_id="w")
    assert _active(db) == 1  # reserved before any gateway request
    outcome(db, c, TRANSIENT, r1)
    assert _active(db) == 0  # not transmitted: released, not a contact
    db.execute(text("UPDATE campaign.messages SET status = 'QUEUED' WHERE campaign_run_id = :r"), {"r": r1})
    db.commit()
    c = ds.claim_message(db, message_id=_mid(db, r1), campaign_run_id=r1, worker_id="w")  # the retry
    outcome(db, c, SENT, r1)
    c = ds.claim_message(db, message_id=_mid(db, r2), campaign_run_id=r2, worker_id="w")
    outcome(db, c, PERM, r2)  # gateway rejection: no contact
    c = ds.claim_message(db, message_id=_mid(db, r3), campaign_run_id=r3, worker_id="w")
    assert c is not None
    outcome(db, c, SENT, r3)
    assert _active(db) == 2  # one retried message counted once + r3


def test_duplicate_delivery_does_not_count_twice(db, published):
    rid = _run_for(db, ONE, 0)
    mid = _mid(db, rid)
    c = ds.claim_message(db, message_id=mid, campaign_run_id=rid, worker_id="w")
    assert ds.claim_message(db, message_id=mid, campaign_run_id=rid, worker_id="w2") is None  # duplicate command
    outcome(db, c, SENT, rid)
    assert _active(db) == 1


def test_released_claim_is_not_a_contact(db, published):
    rid = _run_for(db, ONE, 0)
    c = ds.claim_message(db, message_id=_mid(db, rid), campaign_run_id=rid, worker_id="w")
    assert ds.release_claim(db, c)  # e.g. no rate-limit slot / window closed: never sent
    assert _active(db) == 0


def test_ambiguous_counts_until_reconciled(db, published):
    r1, r2, r3 = (_run_for(db, ONE, i) for i in range(3))
    outcome(db, ds.claim_message(db, message_id=_mid(db, r1), campaign_run_id=r1, worker_id="w"), AMBIG, r1)
    outcome(db, ds.claim_message(db, message_id=_mid(db, r2), campaign_run_id=r2, worker_id="w"), SENT, r2)
    assert ds.claim_message(db, message_id=_mid(db, r3), campaign_run_id=r3, worker_id="w") is None
    assert _msg(db, r3).suppression_reason == "FREQUENCY_CAP"
    # evidence later shows the ambiguous one was never accepted
    freq.set_state_for_message(db, r1, _mid(db, r1, status="FAILED_UNCONFIRMED"), "RELEASED",
                               only_from=("AMBIGUOUS",))
    db.commit()
    assert _active(db) == 1


def test_expired_claim_becomes_ambiguous_contact(db, published):
    rid = _run_for(db, ONE, 0)
    c = ds.claim_message(db, message_id=_mid(db, rid), campaign_run_id=rid, worker_id="crashed")
    assert rec.expire_stale_claims(db, expiry_seconds=0) == 1
    db.rollback()
    st = db.execute(text("SELECT state FROM campaign.contact_frequency WHERE claim_token = CAST(:t AS uuid)"),
                    {"t": c.claim_token}).scalar()
    assert st == "AMBIGUOUS" and _active(db) == 1
    outcome(db, c, SENT, rid)  # late acceptance from the crashed worker
    st = db.execute(text("SELECT state FROM campaign.contact_frequency WHERE claim_token = CAST(:t AS uuid)"),
                    {"t": c.claim_token}).scalar()
    assert st == "CONTACTED" and _active(db) == 1


def _ledger(db, number, hours_ago, *, state="CONTACTED", weight=1, source="ENGINE"):
    db.execute(text("""INSERT INTO campaign.contact_frequency (customer_msisdn, contacted_at, state, weight, source)
                       VALUES (:m, now() - make_interval(hours => :h), :s, :w, :src)"""),
               {"m": number, "h": hours_ago, "s": state, "w": weight, "src": source})
    db.commit()


def _excluded_at_generation(db, rid):
    db.rollback()
    snap = db.execute(text("SELECT exclusion_breakdown FROM campaign.audience_snapshots WHERE campaign_run_id = :r"),
                      {"r": rid}).scalar()
    n = db.execute(text("SELECT count(*) FROM campaign.messages WHERE campaign_run_id = :r"), {"r": rid}).scalar()
    return snap["totals"]["frequency_cap"] == 1 and n == 0


def test_rolling_window_expiry(db, published):
    _ledger(db, ONE, 167)
    _ledger(db, ONE, 10)
    assert _excluded_at_generation(db, _run_for(db, ONE, 0))
    db.execute(text("UPDATE campaign.contact_frequency SET contacted_at = now() - interval '169 hours' "
                    "WHERE contacted_at < now() - interval '100 hours'"))
    db.commit()
    rid2 = _run_for(db, ONE, 1)
    c = ds.claim_message(db, message_id=_mid(db, rid2), campaign_run_id=rid2, worker_id="w")
    assert c is not None  # the oldest contact left the 168 h window
    outcome(db, c, SENT, rid2)
    info = freq.customer(db, ONE)
    assert info["active_contacts"] == 2 and info["remaining"] == 0 and info["next_eligible_at"]


def test_legacy_hold_counts_as_cap(db, published):
    _ledger(db, ONE, 24, state="LEGACY", weight=2, source="LEGACY_IMPORT")
    assert _excluded_at_generation(db, _run_for(db, ONE, 0))


def test_staff_copies_are_exempt(db, published):
    db.execute(text("INSERT INTO campaign.staff_contacts (name, msisdn, is_active) VALUES ('ops', :m, true)"),
               {"m": ONE})
    db.commit()
    _ledger(db, ONE, 1)
    _ledger(db, ONE, 2)
    fresh_projection(db)
    base_id, _ = make_base(db, {"Z1": [msisdn(5)]})
    cid = make_campaign(db, base_id, {"Z1": 1}, cooldown_days=0, staff=True)
    rid = make_run(db, cid)
    cs.generate_audience(db, rid)
    ds.queue_run_messages(db, rid)
    c = ds.claim_message(db, message_id=_mid(db, rid), campaign_run_id=rid, worker_id="w")
    assert c is not None and c.is_staff
    outcome(db, c, SENT, rid, staff=True)
    assert _active(db) == 2  # the compliance copy took no ledger entry


def test_audience_generation_and_prefilter_exclude_capped_customers(db, published):
    capped, free = msisdn(1), msisdn(2)
    _ledger(db, capped, 5)
    _ledger(db, capped, 6)
    fresh_projection(db)
    base_id, bv = make_base(db, {"Z1": [capped, free]})
    cid = make_campaign(db, base_id, {"Z1": 2}, cooldown_days=0)
    rid = make_run(db, cid)
    cs.generate_audience(db, rid)
    db.rollback()
    snap = db.execute(text("SELECT exclusion_breakdown FROM campaign.audience_snapshots WHERE campaign_run_id = :r"),
                      {"r": rid}).scalar()
    assert snap["totals"]["frequency_cap"] == 1 and snap["totals"]["selected"] == 1
    from app.audience.eligibility import compute_eligibility_preview
    p = compute_eligibility_preview(db, base_version_id=bv, excluded_product_codes=["AFYACALL_SUBSCRIBER"],
                                    campaign_category="GENERAL")
    assert p["frequency_excluded"] == 1 and p["final_eligible"] == 1
    ds.queue_run_messages(db, rid)
    mid = _mid(db, rid, free)
    _ledger(db, free, 1)
    _ledger(db, free, 2)  # reached the cap after queueing (another campaign)
    [cand] = elig.load_dispatch_candidates(db, rid, [mid])
    assert cand.reason == "FREQUENCY_CAP"
