"""Migration 0014: cooldown and rotation history back-filled from messages
written by the pre-Phase-2 engine (which never wrote cooldown_state and
had no rotation membership)."""

import importlib.util
from pathlib import Path

from sqlalchemy import text

from app.core.db import engine
from app.services.campaign_service import generate_audience

from .factory import fresh_projection, make_base, make_campaign, make_run, msisdn

MIGRATION = Path(__file__).resolve().parents[2] / "migrations/versions/0014_upgrade_continuity_backfill.py"


def run_migration():
    spec = importlib.util.spec_from_file_location("m0014", MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with engine.begin() as conn:
        mod.op = type("Op", (), {"execute": staticmethod(lambda sql: conn.execute(text(sql)))})
        mod.upgrade()


def legacy_run(db, cid, numbers, statuses, *, day=0, zone="DAR", updated="now()"):
    rid = make_run(db, cid, day=day, status="COMPLETED")
    for m, st in zip(numbers, statuses, strict=True):
        db.execute(text("INSERT INTO campaign.audience_members (campaign_run_id, customer_msisdn, zone, eligible) "
                        "VALUES (:r, :m, :z, true)"), {"r": rid, "m": m, "z": zone})
        db.execute(text(f"""INSERT INTO campaign.messages (campaign_run_id, customer_msisdn, channel, status,
                            message_body, last_outcome, updated_at)
                            VALUES (:r, :m, 'SMS', :s, 'legacy', :o, {updated})"""),
                   {"r": rid, "m": m, "s": st, "o": "REJECTED_PERMANENT" if st == "DEAD" else None})
    db.execute(text("""INSERT INTO campaign.rotation_state (base_id, zone, last_offset, cycle_number, algorithm)
                       SELECT c.base_id, :z, :n, 1, 'positional' FROM campaign.campaigns c WHERE c.id = :c
                       ON CONFLICT DO NOTHING"""), {"z": zone, "n": len(numbers), "c": cid})
    db.commit()
    return rid


def test_backfill_prevents_recontact_after_upgrade(db):
    fresh_projection(db)
    nums = [msisdn(i) for i in range(10)]
    base_id, _ = make_base(db, {"DAR": nums})
    cid = make_campaign(db, base_id, {"DAR": 4})
    legacy_run(db, cid, nums[:4], ["SENT", "FAILED_UNCONFIRMED", "DEAD", "CANCELLED"])
    old = legacy_run(db, cid, nums[4:5], ["SENT"], day=1, updated="now() - interval '30 days'")
    run_migration()
    run_migration()  # idempotent

    cool = dict(db.execute(text("SELECT customer_msisdn, last_outcome FROM campaign.cooldown_state")).all())
    assert cool == {nums[0]: "SENT", nums[1]: "FAILED_UNCONFIRMED"}  # expired (30 d old) not back-filled
    members = dict(db.execute(text("SELECT customer_msisdn, state FROM campaign.rotation_members")).all())
    assert members == {nums[0]: "CONTACTED", nums[1]: "AMBIGUOUS", nums[2]: "FAILED", nums[4]: "CONTACTED"}
    assert old  # nums[4]: contacted in cycle 1 long ago - consumed for the cycle, no longer in cooldown

    rid = make_run(db, cid, day=2)
    generate_audience(db, rid)
    picked = {m for (m,) in db.execute(text("SELECT customer_msisdn FROM campaign.audience_members "
                                            "WHERE campaign_run_id = :r AND eligible"), {"r": rid})}
    # nums[3] (cancelled, never contacted) is available again; contacted ones are not re-selected
    assert picked == {nums[3], nums[5], nums[6], nums[7]}


def test_backfill_skips_staff_and_respects_existing_longer_cooldown(db):
    fresh_projection(db)
    nums = [msisdn(100 + i) for i in range(3)]
    base_id, _ = make_base(db, {"DAR": nums})
    cid = make_campaign(db, base_id, {"DAR": 3})
    db.execute(text("INSERT INTO campaign.staff_contacts (name, msisdn, is_active) VALUES ('s', :m, true)"),
               {"m": nums[0]})
    db.execute(text("""INSERT INTO campaign.cooldown_state (customer_msisdn, campaign_category, cooldown_until)
                       VALUES (:m, 'GENERAL', now() + interval '60 days')"""), {"m": nums[1]})
    db.commit()
    legacy_run(db, cid, nums, ["SENT", "SENT", "SENT"])
    run_migration()
    rows = dict(db.execute(text("SELECT customer_msisdn, cooldown_until > now() + interval '30 days' "
                                "FROM campaign.cooldown_state")).all())
    assert nums[0] not in rows and rows[nums[1]] is True and rows[nums[2]] is False
