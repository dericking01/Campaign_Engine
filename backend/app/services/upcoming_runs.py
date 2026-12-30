"""What the scheduler will do next, for campaigns that have no run yet.

A scheduled campaign has no run until the scheduler prepares it
(window start - prepare_minutes_before), so between approval and that moment
the run monitor would otherwise show nothing. For each active schedule this
reports its next date without a run and why it is waiting:

* WAITING          prepares at ``prepare_at``;
* PREPARING        preparation time has passed; the scheduler creates the run
                   within a minute;
* NEEDS_APPROVAL   not approved, or approved without automation;
* WILL_BE_MISSED   today's start was missed and catch-up is off, so the
                   scheduler is about to skip today;
* SKIPPED / DEFERRED  the scheduler recorded today as skipped or deferred
                   (``detail`` says why), with the following date if any.

Read-only; mirrors the checks in automation_service.process_schedule.
"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.services import scheduling as cal
from app.services.campaign_service import ACTIVE_RUN_STATUSES
from app.services.settings_service import automation_now

_FINAL_TODAY = ("SKIPPED_MISSED", "SKIPPED_NOT_AUTHORISED", "SKIPPED_OVERLAP", "SKIPPED_SERIES",
                "DEFERRED_STALE_PROJECTION", "RUN_FAILED", "RESUME_DEFERRED")


def upcoming(db: Session) -> dict:
    settings = get_settings()
    now = automation_now(db)
    scheds = [dict(r) for r in db.execute(text("""
        SELECT s.id, s.campaign_id, c.name AS campaign_name, c.channels, c.approval_status, c.automation_enabled,
               s.schedule_type, s.run_date, s.weekdays, s.month_days, s.start_date, s.end_date, s.window_start,
               s.window_end, s.timezone, s.prepare_minutes_before, s.catch_up_missed, s.continue_next_window,
               s.plan_id
        FROM campaign.schedules s JOIN campaign.campaigns c ON c.id = s.campaign_id
        WHERE s.status = 'ACTIVE' AND c.archived_at IS NULL
    """)).mappings()]
    out = []
    for s in scheds:
        today = now.astimezone(cal.tz_of(s)).date()
        dates = [date.fromisoformat(d) for d in cal.next_planned_dates(s, 3, today)]
        runs = db.execute(text("""
            SELECT run_date, status, completed_at FROM campaign.campaign_runs WHERE campaign_id = :c
              AND (run_date >= :d OR status = ANY(:active) OR completed_at >= :since)"""),
            {"c": s["campaign_id"], "d": today, "active": list(ACTIVE_RUN_STATUSES),
             "since": now - timedelta(hours=24)}).all()
        if any(r.status in ACTIVE_RUN_STATUSES for r in runs):
            continue  # a run of this campaign is live (or carried over): the runs table shows it
        run_dates = {r.run_date for r in runs}
        finished_today = any(r.completed_at and r.completed_at.astimezone(cal.tz_of(s)).date() == today for r in runs)
        free = [d for d in dates if d not in run_dates]
        if not free:
            continue  # its next date already has a run: the runs table shows it
        d = free[0]
        following = free[1].isoformat() if len(free) > 1 else None
        ws, we = cal.window_bounds(s, d)
        prep_at = ws - timedelta(minutes=s["prepare_minutes_before"])
        start_by = we if s["catch_up_missed"] else ws + timedelta(minutes=settings.automation_missed_grace_minutes)
        authorised = s["approval_status"] == "APPROVED" and bool(s["automation_enabled"])

        recorded = None
        if d == today:
            recorded = db.execute(text("""
                SELECT action, detail, created_at FROM campaign.schedule_executions
                WHERE schedule_id = :s AND planned_date = :d AND action = ANY(:a)
                ORDER BY id DESC LIMIT 1"""), {"s": s["id"], "d": today, "a": list(_FINAL_TODAY)}).mappings().first()

        if recorded and recorded["action"] != "SKIPPED_NOT_AUTHORISED" and finished_today and following is None:
            continue  # a carried-over run already served this campaign today; nothing more is due
        if recorded and recorded["action"] != "SKIPPED_NOT_AUTHORISED":
            state = "DEFERRED" if recorded["action"].startswith(("DEFERRED", "RESUME")) else "SKIPPED"
            detail = f"{recorded['action'].replace('_', ' ').lower()}: {recorded['detail'] or ''}".rstrip(": ")
        elif not authorised:
            state = "NEEDS_APPROVAL"
            detail = ("approved without automation" if s["approval_status"] == "APPROVED"
                      else f"approval status {s['approval_status']}")
        elif d == today and now >= start_by:
            state = "WILL_BE_MISSED"
            detail = f"not started by {start_by:%H:%M} and catch-up of a missed start is off"
        elif now < prep_at:
            state, detail = "WAITING", None
        else:
            state, detail = "PREPARING", "the scheduler creates the run within a minute"
        out.append({
            "schedule_id": s["id"], "campaign_id": s["campaign_id"], "campaign_name": s["campaign_name"],
            "channels": list(s["channels"] or []), "schedule_type": s["schedule_type"],
            "date": d.isoformat(), "prepare_at": prep_at.isoformat(), "window_start": ws.isoformat(),
            "window_end": we.isoformat(), "start_by": start_by.isoformat(),
            "catch_up_missed": bool(s["catch_up_missed"]), "continue_next_window": bool(s["continue_next_window"]),
            "state": state, "detail": detail, "following_date": following,
        })
    out.sort(key=lambda u: u["prepare_at"])
    return {"now": now.isoformat(), "upcoming": out[:50]}
