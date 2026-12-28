"""Mandatory campaign hours (08:00-18:30 EAT) against a real Postgres."""

from datetime import date, datetime, time, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.services import automation_service as auto
from app.services import campaign_hours as ch
from app.services import campaign_service as cs
from app.services import dispatch_service as ds
from tests.integration.factory import fresh_projection, make_base, make_campaign, make_run, msisdn, run_status

EAT = ZoneInfo("Africa/Dar_es_Salaam")


def at(hh, mm):
    return datetime.combine(date(2027, 3, 1), time(hh, mm), EAT).astimezone(timezone.utc)


@pytest.fixture
def campaign(db):
    fresh_projection(db)
    base_id, _ = make_base(db, {"Z1": [msisdn(i) for i in range(5)]}, name=f"hours-{datetime.now().timestamp()}")
    return make_campaign(db, base_id, {"Z1": 5}, name="hours-itest")


def test_manual_start_refused_after_closing(db, campaign, monkeypatch):
    monkeypatch.setattr(ch, "_now", lambda db=None: at(18, 30))
    rid = make_run(db, campaign, status="READY")
    with pytest.raises(cs.CampaignNotRunnable, match="campaign hours closed"):
        ds.request_run_start(db, rid, None)
    db.rollback()
    assert run_status(db, rid) == "READY"


def test_manual_start_refused_before_opening(db, campaign, monkeypatch):
    monkeypatch.setattr(ch, "_now", lambda db=None: at(7, 59))
    rid = make_run(db, campaign, status="READY")
    with pytest.raises(cs.CampaignNotRunnable, match="campaign hours closed"):
        ds.request_run_start(db, rid, None)


def test_resume_refused_outside_hours(db, campaign, monkeypatch):
    monkeypatch.setattr(ch, "_now", lambda db=None: at(19, 0))
    rid = make_run(db, campaign, status="PAUSED")
    with pytest.raises(cs.CampaignNotRunnable, match="campaign hours closed"):
        ds.resume_run(db, rid, None)
    db.rollback()
    assert run_status(db, rid) == "PAUSED"


def test_running_runs_paused_at_1830_and_queue_kept(db, campaign):
    rid = make_run(db, campaign, status="RUNNING")
    db.execute(text("""INSERT INTO campaign.messages (campaign_run_id, customer_msisdn, channel, status)
                       VALUES (:r, :m, 'SMS', 'QUEUED')"""), {"r": rid, "m": msisdn(1)})
    db.commit()
    assert auto.pause_outside_campaign_hours(db, at(18, 29)) == 0
    assert run_status(db, rid) == "RUNNING"
    assert auto.pause_outside_campaign_hours(db, at(18, 30)) >= 1
    assert run_status(db, rid) == "PAUSED"
    reason, queued = db.execute(text("""SELECT r.status_reason, (SELECT count(*) FROM campaign.messages m
                                        WHERE m.campaign_run_id = r.id AND m.status = 'QUEUED')
                                        FROM campaign.campaign_runs r WHERE r.id = :r"""), {"r": rid}).one()
    assert reason == ch.CLOSED_REASON and queued == 1  # nothing cancelled or skipped


def test_schedule_outside_hours_rejected(db, campaign):
    from app.api.routers.campaigns import ScheduleIn, set_schedule

    user = SimpleNamespace(id=None)
    for ws, we in ((time(8, 0), time(20, 0)), (time(7, 0), time(12, 0))):
        with pytest.raises(HTTPException) as e:
            set_schedule(campaign, ScheduleIn(schedule_type="RECURRING", weekdays=[1], window_start=ws, window_end=we),
                         db, user)
        assert e.value.status_code == 400 and "08:00-18:30" in e.value.detail
