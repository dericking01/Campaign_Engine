"""Planner against real Postgres with an accelerated clock: weekly and
monthly recurrence over many days, one-time plan approval and its
invalidation, priority, per-entry daily target, series gaps, pause/cancel
and restart safety (all state in Postgres)."""

import json
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from app.models.campaigns import Campaign
from app.services import automation_service as auto
from app.services import campaign_service as cs
from app.services import plan_service as ps
from app.services import strategy_service as ss
from app.services import template_service as ts

from .factory import fresh_projection, make_base, make_campaign, msisdn

EAT = ZoneInfo("Africa/Dar_es_Salaam")
START = date(2027, 3, 1)  # a Monday


def at(d: date, hh=7, mm=40):
    return datetime.combine(d, time(hh, mm), EAT).astimezone(timezone.utc)


@pytest.fixture
def actor(db):
    db.execute(text("UPDATE campaign.system_settings SET value = 'true' WHERE key = 'automation_enabled'"))
    db.execute(text("DELETE FROM campaign.schedule_executions"))
    uid = db.execute(text("INSERT INTO campaign.users (email, password_hash, role) VALUES "
                          "('planner@itest.example', 'x', 'SUPER_ADMIN') ON CONFLICT (email) DO UPDATE "
                          "SET role = EXCLUDED.role RETURNING id")).scalar()
    db.commit()
    fresh_projection(db)
    return SimpleNamespace(id=uid)


def _campaign(db, name, n=10, quota=4):
    base_id, _ = make_base(db, {"Z1": [msisdn(i) for i in range(n)]}, name=f"b-{name}")
    return make_campaign(db, base_id, {"Z1": quota}, cooldown_days=0, name=name, approved=False)


def _plan(db, actor, entries, recurrence="WEEKLY", end=None):
    pid = ps.create_plan(db, {"name": "itest plan", "start_date": START, "end_date": end,
                              "recurrence": recurrence}, actor.id)
    for e in entries:
        ps.add_entry(db, pid, e, actor.id)
    db.commit()
    return pid


def _approve(db, pid, actor):
    ps.approve_plan(db, pid, actor, lambda d, c: None)
    db.commit()


def _day(db, d):
    """One simulated day: the prepare tick, then audience generation (what
    worker-audience does) and completion, so the next day can run."""
    for hh in (7, 8):
        for s in auto._schedules(db):
            auto._handle_schedule(db, s, at(d, hh))
    ps.complete_finished_plans(db, d)
    for (rid,) in db.execute(text("SELECT id FROM campaign.campaign_runs WHERE run_date = :d AND status = 'PENDING'"),
                             {"d": d}).all():
        cs.generate_audience(db, rid)
        db.execute(text("UPDATE campaign.campaign_runs SET status = 'COMPLETED', started_at = now(), "
                        "completed_at = now() WHERE id = :r"), {"r": rid})
        db.execute(text("UPDATE campaign.rotation_members SET state = 'RELEASED' WHERE campaign_run_id = :r"),
                   {"r": rid})
    db.commit()


def _run_dates(db, cid):
    return [r[0] for r in db.execute(text("SELECT run_date FROM campaign.campaign_runs WHERE campaign_id = :c "
                                          "ORDER BY run_date"), {"c": cid})]


def test_weekly_plan_runs_only_on_planned_days_after_approval(db, actor):
    cid = _campaign(db, "weekly")
    pid = _plan(db, actor, [{"campaign_id": cid, "day_of_week": 0, "window_start": "08:00", "window_end": "12:00"},
                            {"campaign_id": cid, "day_of_week": 3, "window_start": "09:00", "window_end": "18:30"}])
    _day(db, START)
    assert _run_dates(db, cid) == []  # draft plan: nothing executes
    _approve(db, pid, actor)
    assert ps.plan_out(db, pid)["status"] == "ACTIVE"
    for i in range(1, 21):
        _day(db, START + timedelta(days=i))
    # Mondays and Thursdays between day 1 and day 20 (Mar 4, 8, 11, 15, 18)
    assert _run_dates(db, cid) == [date(2027, 3, d) for d in (4, 8, 11, 15, 18)]
    # Restart safety: replaying a day's ticks never creates a second run.
    _day(db, date(2027, 3, 18))
    assert len(_run_dates(db, cid)) == 5


def test_monthly_plan_clamps_to_month_end(db, actor):
    cid = _campaign(db, "monthly")
    pid = _plan(db, actor, [{"campaign_id": cid, "day_of_month": 31}], recurrence="MONTHLY", end=date(2027, 5, 31))
    _approve(db, pid, actor)
    d = START
    while d <= date(2027, 5, 31):
        _day(db, d)
        d += timedelta(days=1)
    assert _run_dates(db, cid) == [date(2027, 3, 31), date(2027, 4, 30), date(2027, 5, 31)]
    _day(db, date(2027, 6, 1))
    assert ps.plan_out(db, pid)["status"] == "COMPLETED"


def test_material_change_invalidates_plan_and_blocks_execution(db, actor):
    cid = _campaign(db, "inval")
    pid = _plan(db, actor, [{"campaign_id": cid, "day_of_week": 0}])
    _approve(db, pid, actor)
    assert ps.approval(db, pid)["status"] == "APPROVED"
    # The campaign's content changes after the plan was approved.
    db.execute(text("UPDATE campaign.campaigns SET message_template = 'changed' WHERE id = :c"), {"c": cid})
    db.commit()
    assert ps.approval(db, pid)["status"] == "INVALIDATED"
    _day(db, START)
    assert _run_dates(db, cid) == []
    acts = {r[0] for r in db.execute(text("SELECT action FROM campaign.schedule_executions"))}
    assert acts == {"SKIPPED_NOT_AUTHORISED"}
    # Editing an entry also voids approval and disables the plan's schedules.
    _approve(db, pid, actor)
    entry = ps.get_plan(db, pid)["entries"][0]
    ps.update_entry(db, pid, entry["id"], {"window_start": "09:00"})
    db.commit()
    out = ps.plan_out(db, pid)
    assert out["approval"]["status"] == "INVALIDATED" and out["status"] == "DRAFT"
    with pytest.raises(ps.PlanConflict):
        ps.resume_plan(db, pid, actor.id)


def test_priority_order_and_daily_target_override(db, actor):
    hi, lo = _campaign(db, "high", quota=4), _campaign(db, "low", quota=4)
    pid = _plan(db, actor, [{"campaign_id": lo, "day_of_week": 0, "priority": 50},
                            {"campaign_id": hi, "day_of_week": 0, "priority": 10, "daily_target": 2}])
    _approve(db, pid, actor)
    assert [s["campaign_id"] for s in auto._schedules(db)] == [hi, lo]
    _day(db, START + timedelta(days=7))
    eligible = dict(db.execute(text("""SELECT r.campaign_id, count(*) FROM campaign.audience_members a
                                       JOIN campaign.campaign_runs r ON r.id = a.campaign_run_id GROUP BY 1""")).all())
    assert eligible == {hi: 2, lo: 4}
    with pytest.raises(ps.PlanConflict):  # the same campaign twice on one day
        ps.add_entry(db, pid, {"campaign_id": hi, "day_of_week": 0}, actor.id)


def test_series_respects_gap_and_stops_after_last_step(db, actor):
    cid = _campaign(db, "series")
    tids = []
    for i in (1, 2):
        tid = ts.create_template(db, {"name": f"step{i}", "channel": "SMS", "body": f"Hatua {i}"}, None)
        ts.approve_template(db, tid, None)
        tids.append(tid)
    db.execute(text("UPDATE campaign.campaigns SET campaign_type = 'SERIES', series_config = CAST(:s AS jsonb) "
                    "WHERE id = :c"), {"c": cid, "s": json.dumps({"step_gap_days": 3})})
    db.commit()
    c = db.get(Campaign, cid)
    db.refresh(c)
    ss.save_variants(db, c, [{"key": f"S{i}", "channel": "SMS", "template_id": t, "series_step": i}
                             for i, t in enumerate(tids, 1)])
    db.commit()
    pid = _plan(db, actor, [{"campaign_id": cid, "day_of_week": d} for d in range(7)])
    _approve(db, pid, actor)
    for i in range(10):
        _day(db, START + timedelta(days=i))
    assert _run_dates(db, cid) == [START, START + timedelta(days=3)]
    details = {r[0] for r in db.execute(text("SELECT detail FROM campaign.schedule_executions "
                                             "WHERE action = 'SKIPPED_SERIES'"))}
    assert any("series complete" in d for d in details)


def test_pause_and_cancel_stop_execution(db, actor):
    cid = _campaign(db, "pause")
    pid = _plan(db, actor, [{"campaign_id": cid, "day_of_week": d} for d in range(7)])
    _approve(db, pid, actor)
    ps.pause_plan(db, pid, actor.id)
    _day(db, START)
    assert _run_dates(db, cid) == []
    ps.resume_plan(db, pid, actor.id)
    _day(db, START + timedelta(days=1))
    assert _run_dates(db, cid) == [START + timedelta(days=1)]
    ps.cancel_plan(db, pid, actor.id)
    _day(db, START + timedelta(days=2))
    assert len(_run_dates(db, cid)) == 1


def test_calendar_shows_occurrences_capacity_and_frequency_warning(db, actor):
    cid = _campaign(db, "cal")
    pid = _plan(db, actor, [{"campaign_id": cid, "day_of_week": d} for d in (0, 2, 4)])
    cal = ps.calendar(db, START, START + timedelta(days=6))
    occ = [o for o in cal["occurrences"] if o["plan_id"] == pid]
    assert [o["date"] for o in occ] == ["2027-03-01", "2027-03-03", "2027-03-05"]
    assert all(o["status"] in ("BLOCKED", "SKIPPED") for o in occ)
    assert any("frequency cap" in w for o in occ for w in o["warnings"])
    assert occ[0]["estimated_audience"] == 4 and len(cal["capacity"]) == 7
