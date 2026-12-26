"""Phase 3: scheduler, approval gate and one-active-run guarantees against a
real Postgres (scratch DB). The tick is driven directly with a fixed clock."""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from app.services import automation_service as auto
from app.services import campaign_service as cs
from tests.integration.factory import fresh_projection, make_base, make_campaign, msisdn

EAT = ZoneInfo("Africa/Dar_es_Salaam")
DAY = date(2027, 3, 1)


def at(hh, mm, day=0):
    return datetime.combine(DAY + timedelta(days=day), time(hh, mm), EAT).astimezone(timezone.utc)


@pytest.fixture
def setup(db):
    db.execute(text("UPDATE campaign.system_settings SET value = 'true' WHERE key = 'automation_enabled'"))
    db.execute(text("DELETE FROM campaign.schedule_executions"))
    db.commit()
    fresh_projection(db)
    base_id, _ = make_base(db, {"Z1": [msisdn(i) for i in range(20)]}, name=f"auto-{datetime.now().timestamp()}")
    cid = make_campaign(db, base_id, {"Z1": 5}, name="auto-itest")
    db.execute(text("""INSERT INTO campaign.schedules (campaign_id, schedule_type, weekdays, start_date, window_start,
                       window_end, prepare_minutes_before, status) VALUES (:c, 'RECURRING', '{1,2,3,4,5,6,7}', :d,
                       '08:00', '20:00', 30, 'ACTIVE')"""), {"c": cid, "d": DAY})
    db.commit()
    from tests.integration.factory import approve
    approve(db, cid)  # the schedule is part of the approved configuration
    db.execute(text("UPDATE campaign.campaigns SET automation_enabled = true WHERE id = :c"), {"c": cid})
    db.commit()
    sched = dict(db.execute(text("SELECT * FROM campaign.schedules WHERE campaign_id = :c"), {"c": cid}).mappings().one())
    return cid, sched


def acts(db, cid):
    return {r[0] for r in db.execute(text("SELECT action FROM campaign.schedule_executions WHERE campaign_id = :c"),
                                     {"c": cid})}


def test_before_prepare_time_nothing_happens(db, setup):
    cid, sched = setup
    auto._handle_schedule(db, sched, at(7, 0))
    assert acts(db, cid) == set()


def test_prepare_creates_exactly_one_run(db, setup):
    cid, sched = setup
    auto._handle_schedule(db, sched, at(7, 35))
    auto._handle_schedule(db, sched, at(7, 36))  # idempotent
    runs = db.execute(text("SELECT trigger, schedule_id FROM campaign.campaign_runs WHERE campaign_id = :c"),
                      {"c": cid}).all()
    assert len(runs) == 1 and runs[0].trigger == "SCHEDULE" and runs[0].schedule_id == sched["id"]
    assert "RUN_CREATED" in acts(db, cid)


def test_missed_window_is_skipped(db, setup):
    cid, sched = setup
    auto._handle_schedule(db, sched, at(9, 0))
    assert "SKIPPED_MISSED" in acts(db, cid)
    assert db.execute(text("SELECT count(*) FROM campaign.campaign_runs WHERE campaign_id = :c"), {"c": cid}).scalar() == 0


def test_not_authorised_without_automation(db, setup):
    cid, sched = setup
    db.execute(text("UPDATE campaign.campaigns SET automation_enabled = false WHERE id = :c"), {"c": cid})
    db.commit()
    auto._handle_schedule(db, sched, at(7, 40))
    assert acts(db, cid) == {"SKIPPED_NOT_AUTHORISED"}


def test_edit_voids_approval(db, setup):
    cid, sched = setup
    db.execute(text("UPDATE campaign.campaigns SET message_template = 'changed' WHERE id = :c"), {"c": cid})
    db.commit()
    from app.models.campaigns import Campaign
    c = db.get(Campaign, cid)
    db.refresh(c)
    with pytest.raises(cs.CampaignNotRunnable):
        cs.assert_runnable(db, c)
    auto._handle_schedule(db, sched, at(7, 40))
    assert "SKIPPED_NOT_AUTHORISED" in acts(db, cid)


def test_db_refuses_two_active_runs(db, setup):
    cid, _ = setup
    db.execute(text("INSERT INTO campaign.campaign_runs (campaign_id, run_date, status) VALUES (:c, :d, 'READY')"),
               {"c": cid, "d": DAY})
    db.commit()
    with pytest.raises(Exception):
        db.execute(text("INSERT INTO campaign.campaign_runs (campaign_id, run_date, status) VALUES (:c, :d, 'PENDING')"),
                   {"c": cid, "d": DAY + timedelta(days=1)})
        db.commit()
    db.rollback()
