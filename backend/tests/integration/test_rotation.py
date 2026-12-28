"""Rotation v2: exact set comparison over many daily cycles, base/eligibility
changes, reservation release rules and concurrent generation."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text

from app.core.db import SessionLocal
from app.rotation import engine as rotation
from app.services import campaign_service as cs

from .factory import (add_cooldown, add_dnd, add_subscribed, fresh_projection, make_base, make_campaign, make_run,
                      msisdn, new_base_version)


def selected(db, rid):
    return {r.customer_msisdn: r.rotation_cycle for r in db.execute(
        text("SELECT customer_msisdn, rotation_cycle FROM campaign.audience_members WHERE campaign_run_id = :r"),
        {"r": rid}).all()}


def finish_run(db, rid, outcome_by_msisdn=None, default="SENT"):
    """Materialise one SMS message per audience member with the given final
    status, complete the run and finalise its rotation reservations."""
    outcome_by_msisdn = outcome_by_msisdn or {}
    for m in selected(db, rid):
        st = outcome_by_msisdn.get(m, default)
        last = "REJECTED_PERMANENT" if st == "DEAD_PERM" else None
        st = "DEAD" if st == "DEAD_PERM" else st
        db.execute(text("""INSERT INTO campaign.messages (campaign_run_id, customer_msisdn, channel, status, last_outcome)
                           VALUES (:r, :m, 'SMS', :s, :l)"""), {"r": rid, "m": m, "s": st, "l": last})
    db.execute(text("UPDATE campaign.campaign_runs SET status = 'COMPLETED' WHERE id = :r"), {"r": rid})
    rotation.finalize_run(db, rid)
    db.commit()


def generate(db, cid, day):
    rid = make_run(db, cid, day=day)
    cs.generate_audience(db, rid)
    return rid


def test_five_plus_cycles_exact_set_comparison(db):
    fresh_projection(db)
    zone = [msisdn(i) for i in range(100)]
    base_id, _ = make_base(db, {"Z1": zone})
    cid = make_campaign(db, base_id, {"Z1": 30}, cooldown_days=0, excluded=())
    contacted_by_cycle: dict[int, list[str]] = defaultdict(list)
    for day in range(20):  # 600 selections over a 100-member zone -> 6 full cycles
        rid = generate(db, cid, day)
        sel = selected(db, rid)
        assert len(sel) == 30  # quota always met (rollover fills the remainder)
        for m, cycle in sel.items():
            contacted_by_cycle[cycle].append(m)
        finish_run(db, rid)
    full_cycles = [c for c in sorted(contacted_by_cycle) if len(contacted_by_cycle[c]) == 100]
    assert len(full_cycles) >= 5
    for c in full_cycles:
        assert len(contacted_by_cycle[c]) == len(set(contacted_by_cycle[c]))  # nobody twice in a cycle
        assert set(contacted_by_cycle[c]) == set(zone)  # everybody exactly once per cycle
    # Deterministic order: cycle 1 starts at the lowest MSISDN.
    assert sorted(contacted_by_cycle[1])[:30] == sorted(zone)[:30]


def test_base_changes_ineligibility_and_release_rules(db):
    fresh_projection(db)
    zone = [msisdn(i) for i in range(20)]
    base_id, _ = make_base(db, {"Z1": zone})
    cid = make_campaign(db, base_id, {"Z1": 5}, cooldown_days=0, excluded=())

    # Day 0: first five; one suppressed, one cancelled-ish (never sent), one ambiguous, one permanent fail.
    r0 = generate(db, cid, 0)
    s0 = sorted(selected(db, r0))
    assert s0 == zone[:5]
    finish_run(db, r0, {s0[0]: "SUPPRESSED", s0[1]: "CANCELLED", s0[2]: "FAILED_UNCONFIRMED", s0[3]: "DEAD_PERM",
                        s0[4]: "DEAD"})  # s0[4]: transient retries exhausted -> released
    states = dict(db.execute(text("SELECT customer_msisdn, state FROM campaign.rotation_members")).all())
    assert states == {s0[0]: "RELEASED", s0[1]: "RELEASED", s0[2]: "AMBIGUOUS", s0[3]: "FAILED", s0[4]: "RELEASED"}

    # Temporary DND on the next customer; new base version adds two and removes one.
    add_dnd(db, [zone[5]])
    added = [msisdn(500), msisdn(501)]
    removed = zone[6]
    new_base_version(db, base_id, {"Z1": [m for m in zone if m != removed] + added})

    r1 = generate(db, cid, 1)
    s1 = set(selected(db, r1))
    # Released customers come back first (lowest MSISDNs), DND skipped, removed never chosen.
    assert {s0[0], s0[1], s0[4]} <= s1
    assert zone[5] not in s1 and removed not in s1 and s0[2] not in s1 and s0[3] not in s1
    finish_run(db, r1)

    add_dnd(db, [zone[5]], active=False)  # DND lifted mid-cycle
    seen = set(s0) | s1
    cycle_of_lifted = None
    for day in range(2, 8):
        r = generate(db, cid, day)
        sel = selected(db, r)
        seen |= {m for m, c in sel.items() if c == 1}
        if zone[5] in sel and cycle_of_lifted is None:
            cycle_of_lifted = sel[zone[5]]
        finish_run(db, r)
    assert cycle_of_lifted == 1  # selected in the SAME cycle once eligible again: no permanent skip
    assert set(added) <= seen  # new customers picked up in the current cycle
    assert removed not in seen


def test_rollover_never_double_picks_within_run(db):
    fresh_projection(db)
    zone = [msisdn(i) for i in range(7)]
    base_id, _ = make_base(db, {"Z1": zone})
    cid = make_campaign(db, base_id, {"Z1": 5}, cooldown_days=0, excluded=())
    r0 = generate(db, cid, 0)
    finish_run(db, r0)
    r1 = generate(db, cid, 1)  # 2 left in cycle 1, then 3 from cycle 2 excluding those 2
    sel = selected(db, r1)
    assert len(sel) == 5 and len(set(sel)) == 5
    assert sorted(c for c in sel.values()) == [1, 1, 2, 2, 2]
    snap = db.execute(text("SELECT exclusion_breakdown FROM campaign.audience_snapshots WHERE campaign_run_id = :r"),
                      {"r": r1}).scalar()
    z = snap["zones"]["Z1"]
    assert z["rolled_over"] is True and z["selected"] == 5 and z["shortfall"] == 0
    assert z["base_members"] == z["dnd"] + z["already_subscribed"] + z["cooldown"] + z["rotation_consumed"] + z["available"]


def test_exhausted_zone_records_shortfall(db):
    fresh_projection(db)
    zone = [msisdn(i) for i in range(4)]
    base_id, _ = make_base(db, {"Z1": zone})
    add_dnd(db, zone[:2])
    cid = make_campaign(db, base_id, {"Z1": 10}, cooldown_days=0, excluded=())
    r0 = generate(db, cid, 0)
    snap = db.execute(text("SELECT exclusion_breakdown FROM campaign.audience_snapshots WHERE campaign_run_id = :r"),
                      {"r": r0}).scalar()
    assert snap["zones"]["Z1"]["selected"] == 2 and snap["zones"]["Z1"]["shortfall"] == 8
    assert snap["zones"]["Z1"]["dnd"] == 2


def test_reserved_customers_blocked_for_concurrent_runs(db):
    fresh_projection(db)
    zone = [msisdn(i) for i in range(50)]
    base_id, _ = make_base(db, {"Z1": zone})
    cids = [make_campaign(db, base_id, {"Z1": 20}, cooldown_days=0, excluded=(), name=f"c{i}") for i in range(3)]
    rids = [make_run(db, c) for c in cids]

    def gen(rid):
        s = SessionLocal()
        try:
            cs.generate_audience(s, rid)
        finally:
            s.close()

    with ThreadPoolExecutor(3) as ex:
        list(ex.map(gen, rids))
    sets = [set(selected(db, r)) for r in rids]
    assert sum(len(s) for s in sets) == 50  # 20 + 20 + 10 (zone exhausted; no rollover while all reserved)
    assert not (sets[0] & sets[1]) and not (sets[0] & sets[2]) and not (sets[1] & sets[2])
    assert db.execute(text("SELECT count(*) FROM campaign.rotation_members WHERE state = 'RESERVED'")).scalar() == 50


def test_breakdown_precedence_is_exact_with_overlaps(db):
    """Overlapping exclusions are counted once, under the first matching
    rule DND > SUBSCRIBED > COOLDOWN > CONSUMED; 'available' equals what
    selection can actually pick."""
    from app.rotation.engine import zone_breakdown

    fresh_projection(db)
    z = [msisdn(500 + i) for i in range(12)]
    base_id, bv = make_base(db, {"ZB": z})
    add_dnd(db, z[0:3])                      # 0,1,2 DND
    add_subscribed(db, z[2:5])               # 2 overlaps DND; 3,4 subscribed
    add_cooldown(db, z[4:7])                 # 4 overlaps subscribed; 5,6 cooldown
    db.execute(text("""INSERT INTO campaign.rotation_members (base_id, customer_msisdn, zone, cycle_number, state)
                       SELECT :b, m, 'ZB', 1, s FROM unnest(CAST(:ms AS text[]), CAST(:st AS text[])) AS t(m, s)"""),
               {"b": base_id, "ms": [z[6], z[7], z[8], z[9]], "st": ["CONTACTED", "CONTACTED", "RELEASED", "FAILED"]})
    db.commit()
    got = zone_breakdown(db, base_id=base_id, base_version_id=bv, zone="ZB", cycle=1,
                         excluded=["AFYACALL_SUBSCRIBER"], category="GENERAL")
    # 6 overlaps cooldown; 7,9 consumed; 8 released = available; 10,11 available
    assert got == {"base_members": 12, "dnd": 3, "already_subscribed": 2, "cooldown": 2,
                   "rotation_consumed": 2, "available": 3, "frequency_cap": 0, "not_subscribed": 0,
                   "lifecycle_not_matched": 0}
