"""Migration 0016: the frequency ledger is seeded from engine history inside
the window and from legacy cooldown (conservative weight-2 hold)."""

import importlib.util
from pathlib import Path

from sqlalchemy import text

from app.core.db import engine

from .factory import make_base, make_campaign, msisdn
from .test_upgrade_backfill import legacy_run

MIGRATION = Path(__file__).resolve().parents[2] / "migrations/versions/0016_frequency_cap.py"


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_migration():
    """Re-runs 0016's upgrade on the head schema, then restores the head
    suppression-reason constraint (0016 sets its own, narrower list)."""
    mod = _load(MIGRATION, "m0016")
    head = _load(MIGRATION.with_name("0017_templates_strategy_planner.py"), "m0017")
    with engine.begin() as conn:
        op = type("Op", (), {"execute": staticmethod(lambda sql: conn.execute(text(sql)))})
        mod.op = head.op = op
        mod.upgrade()
        head._reason_check(head.REASONS_AFTER)


def test_ledger_backfill(db):
    nums = [msisdn(i) for i in range(6)]
    base_id, _ = make_base(db, {"DAR": nums})
    cid = make_campaign(db, base_id, {"DAR": 3})
    legacy_run(db, cid, nums[:3], ["SENT", "FAILED_UNCONFIRMED", "DEAD"])
    legacy_run(db, cid, nums[3:4], ["SENT"], day=1, updated="now() - interval '8 days'")  # outside the window
    db.execute(text("""INSERT INTO campaign.cooldown_state (customer_msisdn, campaign_category, cooldown_until,
                                                            last_outcome, last_channel)
                       VALUES (:a, 'GENERAL', now() + interval '3 days', 'LEGACY_SENT', 'SMS'),
                              (:b, 'GENERAL', now() - interval '1 day', 'LEGACY_SENT', 'IVR')"""),
               {"a": nums[4], "b": nums[5]})
    db.commit()
    run_migration()
    run_migration()  # idempotent
    rows = {r.customer_msisdn: (r.state, r.weight, r.source) for r in db.execute(text(
        "SELECT customer_msisdn, state, weight, source FROM campaign.contact_frequency")).all()}
    assert rows == {nums[0]: ("CONTACTED", 1, "BACKFILL"), nums[1]: ("AMBIGUOUS", 1, "BACKFILL"),
                    nums[4]: ("LEGACY", 2, "LEGACY_IMPORT")}
    # the legacy hold ends exactly when the legacy cooldown ends
    gap = db.execute(text("""SELECT abs(extract(epoch FROM (f.contacted_at + interval '168 hours') - c.cooldown_until))
                             FROM campaign.contact_frequency f JOIN campaign.cooldown_state c USING (customer_msisdn)
                             WHERE f.source = 'LEGACY_IMPORT'""")).scalar()
    assert gap < 1
