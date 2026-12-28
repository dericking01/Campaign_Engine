"""Campaign planner: plans of scheduled entries, one-time approval, calendar.

A plan entry IS a campaign schedule (campaign.schedules.plan_id), so the
existing scheduler executes it with every guarantee it already has
(advisory-locked tick, one decision per day/action, no stale catch-up,
window-close pause, carry-over). The plan adds:

* recurrence for all its entries (NONE: a date; WEEKLY: a weekday;
  MONTHLY: a day of month - clamped to the month's last day),
* priority (lower first within a tick) and a per-entry daily_target,
* ONE approval for the whole plan: it approves each entry campaign's current
  configuration and stores a plan hash over the plan, its entries and those
  campaign hashes. Any material change (plan dates, an entry, a campaign's
  content/audience/config) makes the hash differ: the plan is INVALIDATED
  and nothing of it executes until it is approved again.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.campaigns import Campaign
from app.services import campaign_hours
from app.services import scheduling as cal

RECURRENCES = ("NONE", "WEEKLY", "MONTHLY")
CARRY = ("NONE", "NEXT_WINDOW")
PLAN_PAUSED = "plan paused"
HOURS_SECONDS = (datetime.combine(date.min, campaign_hours.CLOSE)
                 - datetime.combine(date.min, campaign_hours.OPEN)).seconds


class PlanError(ValueError):
    pass


class PlanConflict(PlanError):
    pass


# --- reads -------------------------------------------------------------------


def _plan_row(db: Session, plan_id: int):
    r = db.execute(text("""
        SELECT p.*, u.full_name AS approved_by_name,
               (SELECT count(*) FROM campaign.schedules s WHERE s.plan_id = p.id AND s.status <> 'CANCELLED')
                   AS entry_count
        FROM campaign.plans p LEFT JOIN campaign.users u ON u.id = p.approved_by WHERE p.id = :id
    """), {"id": plan_id}).mappings().first()
    if r is None:
        raise LookupError("plan not found")
    return r


def _entries(db: Session, plan_id: int) -> list[dict]:
    return [dict(r) for r in db.execute(text("""
        SELECT s.id, s.campaign_id, c.name AS campaign_name, c.channels, COALESCE(c.campaign_type, 'GENERAL')
                   AS campaign_type, COALESCE(c.intent, 'ACQUISITION') AS intent, s.schedule_type, s.run_date,
               s.weekdays, s.month_days, s.window_start, s.window_end, s.priority, s.daily_target,
               s.continue_next_window, s.status, s.start_date, s.end_date, s.timezone, s.plan_id
        FROM campaign.schedules s JOIN campaign.campaigns c ON c.id = s.campaign_id
        WHERE s.plan_id = :p AND s.status <> 'CANCELLED' ORDER BY s.priority, s.id
    """), {"p": plan_id}).mappings()]


def plan_hash(db: Session, plan_id: int) -> str:
    from app.campaigns.content import config_hash
    from app.services.campaign_service import approval_state

    p = _plan_row(db, plan_id)
    entries = _entries(db, plan_id)
    campaigns = {}
    for cid in sorted({e["campaign_id"] for e in entries}):
        campaigns[str(cid)] = approval_state(db, db.get(Campaign, cid))["config_hash"]
    return config_hash({
        "plan": [p["start_date"], p["end_date"], p["recurrence"]],
        "entries": sorted([[e["campaign_id"], e["schedule_type"], e["run_date"], e["weekdays"], e["month_days"],
                            e["window_start"], e["window_end"], e["priority"], e["daily_target"],
                            e["continue_next_window"]] for e in entries], key=str),
        "campaigns": campaigns,
    })


def approval(db: Session, plan_id: int, p=None) -> dict:
    """Current approval state (a stored APPROVED whose hash no longer
    matches reads as INVALIDATED)."""
    p = p or _plan_row(db, plan_id)
    st, reason = p["approval_status"], p["invalidated_reason"]
    if st == "APPROVED" and p["approved_config_hash"] != plan_hash(db, plan_id):
        st, reason = "INVALIDATED", "a campaign or entry of the plan changed since approval"
    return {"status": st, "approved_by_name": p["approved_by_name"],
            "approved_at": p["approved_at"].isoformat() if p["approved_at"] else None, "invalidated_reason": reason}


def is_executable(db: Session, plan_id: int) -> tuple[bool, str]:
    p = _plan_row(db, plan_id)
    if p["status"] != "ACTIVE":
        return False, f"plan is {p['status']}"
    a = approval(db, plan_id, p)
    if a["status"] != "APPROVED":
        return False, f"plan approval {a['status']}: {a['invalidated_reason'] or 'approval required'}"
    return True, ""


def plan_out(db: Session, plan_id: int) -> dict:
    p = _plan_row(db, plan_id)
    return {"id": p["id"], "name": p["name"], "description": p["description"],
            "start_date": p["start_date"].isoformat(), "end_date": p["end_date"].isoformat() if p["end_date"] else None,
            "recurrence": p["recurrence"], "status": p["status"], "approval": approval(db, plan_id, p),
            "entry_count": p["entry_count"], "created_at": p["created_at"].isoformat(),
            "updated_at": p["updated_at"].isoformat()}


def entry_out(e: dict) -> dict:
    wd, md = e.get("weekdays") or [], e.get("month_days") or []
    return {"id": e["id"], "campaign_id": e["campaign_id"], "campaign_name": e["campaign_name"],
            "channels": list(e["channels"] or []), "campaign_type": e["campaign_type"], "intent": e["intent"],
            "day_of_week": (wd[0] - 1) if e["schedule_type"] == "RECURRING" and wd else None,
            "day_of_month": md[0] if e["schedule_type"] == "MONTHLY" and md else None,
            "date": e["run_date"].isoformat() if e["schedule_type"] == "ONE_TIME" and e["run_date"] else None,
            "window_start": e["window_start"].strftime("%H:%M"), "window_end": e["window_end"].strftime("%H:%M"),
            "priority": e["priority"], "daily_target": e["daily_target"],
            "carry_over": "NEXT_WINDOW" if e["continue_next_window"] else "NONE"}


def list_plans(db: Session) -> list[dict]:
    return [plan_out(db, r[0]) for r in db.execute(text("SELECT id FROM campaign.plans ORDER BY id DESC"))]


def get_plan(db: Session, plan_id: int) -> dict:
    return {"plan": plan_out(db, plan_id), "entries": [entry_out(e) for e in _entries(db, plan_id)]}


# --- writes ------------------------------------------------------------------


def _invalidate(db: Session, plan_id: int, reason: str) -> None:
    """A material change: approval is void; an active plan stops executing
    (its schedules are disabled) until approved again."""
    db.execute(text("""
        UPDATE campaign.plans SET approval_status = CASE WHEN approval_status = 'APPROVED' THEN 'INVALIDATED'
                                                         ELSE approval_status END,
               invalidated_reason = CASE WHEN approval_status = 'APPROVED' THEN :r ELSE invalidated_reason END,
               status = CASE WHEN status IN ('APPROVED','ACTIVE') THEN 'DRAFT' ELSE status END, updated_at = now()
        WHERE id = :id"""), {"id": plan_id, "r": reason})
    db.execute(text("UPDATE campaign.schedules SET status = 'DISABLED', is_active = false, updated_at = now() "
                    "WHERE plan_id = :id AND status = 'ACTIVE'"), {"id": plan_id})


def _editable(db: Session, plan_id: int):
    p = _plan_row(db, plan_id)
    if p["status"] in ("CANCELLED", "COMPLETED"):
        raise PlanConflict(f"plan is {p['status']}")
    return p


def create_plan(db: Session, data: dict, actor_id: int | None) -> int:
    name = (data.get("name") or "").strip()
    if not name:
        raise PlanError("name is required")
    rec = data.get("recurrence") or "WEEKLY"
    if rec not in RECURRENCES:
        raise PlanError(f"recurrence must be one of {RECURRENCES}")
    start, end = data.get("start_date"), data.get("end_date")
    if start is None:
        raise PlanError("start_date is required")
    if end is not None and end < start:
        raise PlanError("end_date is before start_date")
    return db.execute(text("""
        INSERT INTO campaign.plans (name, description, start_date, end_date, recurrence, created_by)
        VALUES (:n, :d, :s, :e, :r, :u) RETURNING id"""),
        {"n": name, "d": data.get("description"), "s": start, "e": end, "r": rec, "u": actor_id}).scalar()


def update_plan(db: Session, plan_id: int, data: dict) -> None:
    p = _editable(db, plan_id)
    start = data.get("start_date", p["start_date"])
    end = data.get("end_date", p["end_date"]) if "end_date" in data else p["end_date"]
    rec = data.get("recurrence") or p["recurrence"]
    if rec not in RECURRENCES:
        raise PlanError(f"recurrence must be one of {RECURRENCES}")
    if end is not None and end < start:
        raise PlanError("end_date is before start_date")
    if rec != p["recurrence"] and p["entry_count"]:
        raise PlanConflict("remove the entries before changing the plan's recurrence")
    material = (start, end, rec) != (p["start_date"], p["end_date"], p["recurrence"])
    db.execute(text("""UPDATE campaign.plans SET name = :n, description = :d, start_date = :s, end_date = :e,
                           recurrence = :r, updated_at = now() WHERE id = :id"""),
               {"id": plan_id, "n": (data.get("name") or p["name"]).strip(),
                "d": data.get("description", p["description"]), "s": start, "e": end, "r": rec})
    db.execute(text("UPDATE campaign.schedules SET start_date = :s, end_date = :e, updated_at = now() "
                    "WHERE plan_id = :id AND schedule_type <> 'ONE_TIME'"), {"id": plan_id, "s": start, "e": end})
    if material:
        _invalidate(db, plan_id, "plan dates or recurrence changed")


def _hhmm(v) -> time:
    if isinstance(v, time):
        return v
    try:
        h, m = str(v)[:5].split(":")
        return time(int(h), int(m))
    except (ValueError, TypeError) as exc:
        raise PlanError(f"invalid time {v!r} (HH:MM)") from exc


def _entry_fields(db: Session, p, data: dict) -> dict:
    cid = data.get("campaign_id")
    c = db.get(Campaign, cid) if cid else None
    if c is None:
        raise PlanError("campaign not found")
    if c.archived_at is not None:
        raise PlanError("campaign is archived")
    ws, we = _hhmm(data.get("window_start") or "08:00"), _hhmm(data.get("window_end") or "18:30")
    if not ws < we:
        raise PlanError("window_start must be before window_end")
    if not campaign_hours.window_within_hours(ws, we):
        raise PlanError("the window must lie within the permitted campaign hours 08:00-18:30 EAT")
    carry = data.get("carry_over") or "NONE"
    if carry not in CARRY:
        raise PlanError(f"carry_over must be one of {CARRY}")
    target = data.get("daily_target")
    if target is not None and int(target) <= 0:
        raise PlanError("daily_target must be positive")
    f = {"campaign_id": c.id, "window_start": ws, "window_end": we, "priority": int(data.get("priority") or 100),
         "daily_target": int(target) if target is not None else None, "continue_next_window": carry == "NEXT_WINDOW",
         "run_date": None, "weekdays": None, "month_days": None, "start_date": p["start_date"],
         "end_date": p["end_date"]}
    rec = p["recurrence"]
    if rec == "NONE":
        d = data.get("date")
        if d is None:
            raise PlanError("date is required for a one-off plan entry")
        d = d if isinstance(d, date) else date.fromisoformat(str(d))
        if d < p["start_date"] or (p["end_date"] and d > p["end_date"]):
            raise PlanError("date lies outside the plan period")
        f.update(schedule_type="ONE_TIME", run_date=d, start_date=None, end_date=None)
    elif rec == "WEEKLY":
        dow = data.get("day_of_week")
        if dow is None or not 0 <= int(dow) <= 6:
            raise PlanError("day_of_week (0=Mon..6=Sun) is required for a weekly plan")
        f.update(schedule_type="RECURRING", weekdays=[int(dow) + 1])
    else:
        dom = data.get("day_of_month")
        if dom is None or not 1 <= int(dom) <= 31:
            raise PlanError("day_of_month (1-31) is required for a monthly plan")
        f.update(schedule_type="MONTHLY", month_days=[int(dom)])
    return f


def _assert_no_duplicate(db: Session, plan_id: int, f: dict, exclude_id: int | None) -> None:
    """One run per campaign per day: the same campaign twice on one plan day
    is refused (it could never execute twice)."""
    for e in _entries(db, plan_id):
        if e["id"] == exclude_id or e["campaign_id"] != f["campaign_id"]:
            continue
        same = ((f["schedule_type"] == "ONE_TIME" and e["run_date"] == f["run_date"])
                or (f["schedule_type"] == "RECURRING" and set(e["weekdays"] or []) & set(f["weekdays"]))
                or (f["schedule_type"] == "MONTHLY" and set(e["month_days"] or []) & set(f["month_days"])))
        if same:
            raise PlanConflict(f"campaign {e['campaign_name']} is already planned on that day in this plan")


def add_entry(db: Session, plan_id: int, data: dict, actor_id: int | None) -> dict:
    p = _editable(db, plan_id)
    f = _entry_fields(db, p, data)
    _assert_no_duplicate(db, plan_id, f, None)
    eid = db.execute(text("""
        INSERT INTO campaign.schedules (campaign_id, plan_id, schedule_type, run_date, weekdays, month_days,
            start_date, end_date, window_start, window_end, priority, daily_target, continue_next_window,
            catch_up_missed, status, is_active, created_by)
        VALUES (:campaign_id, :plan_id, :schedule_type, :run_date, :weekdays, :month_days, :start_date, :end_date,
                :window_start, :window_end, :priority, :daily_target, :continue_next_window, false, 'DISABLED',
                false, :u) RETURNING id"""), {**f, "plan_id": plan_id, "u": actor_id}).scalar()
    _invalidate(db, plan_id, "an entry was added")
    return next(entry_out(e) for e in _entries(db, plan_id) if e["id"] == eid)


def update_entry(db: Session, plan_id: int, entry_id: int, data: dict) -> dict:
    p = _editable(db, plan_id)
    cur = next((e for e in _entries(db, plan_id) if e["id"] == entry_id), None)
    if cur is None:
        raise LookupError("entry not found")
    merged = {**entry_out(cur), **{k: v for k, v in data.items() if k != "id"}}
    f = _entry_fields(db, p, merged)
    _assert_no_duplicate(db, plan_id, f, entry_id)
    db.execute(text("""
        UPDATE campaign.schedules SET campaign_id = :campaign_id, schedule_type = :schedule_type, run_date = :run_date,
            weekdays = :weekdays, month_days = :month_days, start_date = :start_date, end_date = :end_date,
            window_start = :window_start, window_end = :window_end, priority = :priority,
            daily_target = :daily_target, continue_next_window = :continue_next_window, updated_at = now()
        WHERE id = :id AND plan_id = :plan_id"""), {**f, "id": entry_id, "plan_id": plan_id})
    _invalidate(db, plan_id, "an entry changed")
    return next(entry_out(e) for e in _entries(db, plan_id) if e["id"] == entry_id)


def delete_entry(db: Session, plan_id: int, entry_id: int) -> None:
    _editable(db, plan_id)
    n = db.execute(text("UPDATE campaign.schedules SET status = 'CANCELLED', is_active = false, updated_at = now() "
                        "WHERE id = :id AND plan_id = :p AND status <> 'CANCELLED'"),
                   {"id": entry_id, "p": plan_id}).rowcount
    if not n:
        raise LookupError("entry not found")
    _invalidate(db, plan_id, "an entry was removed")


def approve_plan(db: Session, plan_id: int, actor, assert_content_ready) -> None:
    """One approval for the plan: each entry campaign's current
    configuration is approved and authorised for automation, then the plan
    hash binds plan, entries and those configurations."""
    from app.core.config import get_settings
    from app.services.campaign_service import approval_state

    p = _editable(db, plan_id)
    entries = _entries(db, plan_id)
    if not entries:
        raise PlanError("a plan needs at least one entry before approval")
    now = datetime.now(timezone.utc)
    for cid in sorted({e["campaign_id"] for e in entries}):
        c = db.get(Campaign, cid)
        if c.archived_at is not None:
            raise PlanConflict(f"campaign {c.name} is archived")
        if get_settings().approval_require_second_person and c.owner_id == actor.id:
            raise PlanConflict(f"you own campaign {c.name}; another person must approve the plan")
        assert_content_ready(db, c)
        st = approval_state(db, c)
        if not st["approved"]:
            c.approval_status, c.approved_by, c.approved_at = "APPROVED", actor.id, now
            c.approved_config_hash = st["config_hash"]
            c.approval_note = f"approved with plan {p['name']}"
        c.automation_enabled = True
    db.flush()
    h = plan_hash(db, plan_id)
    db.execute(text("""UPDATE campaign.plans SET approval_status = 'APPROVED', approved_config_hash = :h,
                           approved_by = :u, approved_at = now(), invalidated_reason = NULL,
                           status = CASE WHEN status = 'PAUSED' THEN 'PAUSED' ELSE 'ACTIVE' END, updated_at = now()
                       WHERE id = :id"""), {"id": plan_id, "h": h, "u": actor.id})
    if p["status"] != "PAUSED":
        db.execute(text("UPDATE campaign.schedules SET status = 'ACTIVE', is_active = true, updated_at = now() "
                        "WHERE plan_id = :id AND status = 'DISABLED'"), {"id": plan_id})


def _plan_runs(db: Session, plan_id: int, statuses: tuple) -> list:
    return db.execute(text("""
        SELECT r.id, r.status, r.status_reason FROM campaign.campaign_runs r
        JOIN campaign.schedules s ON s.id = r.schedule_id WHERE s.plan_id = :p AND r.status = ANY(:st)
    """), {"p": plan_id, "st": list(statuses)}).all()


def pause_plan(db: Session, plan_id: int, actor_id: int | None) -> None:
    from app.services.dispatch_service import pause_run

    p = _editable(db, plan_id)
    if p["status"] not in ("ACTIVE", "APPROVED"):
        raise PlanConflict(f"plan is {p['status']}")
    db.execute(text("UPDATE campaign.plans SET status = 'PAUSED', updated_at = now() WHERE id = :id"), {"id": plan_id})
    db.execute(text("UPDATE campaign.schedules SET status = 'DISABLED', is_active = false, updated_at = now() "
                    "WHERE plan_id = :id AND status = 'ACTIVE'"), {"id": plan_id})
    db.commit()
    for r in _plan_runs(db, plan_id, ("RUNNING",)):
        pause_run(db, r.id, actor_id, reason=PLAN_PAUSED)
        db.commit()


def resume_plan(db: Session, plan_id: int, actor_id: int | None) -> None:
    """Back to ACTIVE (only with a valid approval). Runs the pause stopped
    continue now if campaign hours are open; otherwise they wait as
    window-closed runs and follow the entry's carry-over policy."""
    from app.services.automation_service import WINDOW_CLOSED
    from app.services.dispatch_service import resume_run

    p = _editable(db, plan_id)
    if p["status"] != "PAUSED":
        raise PlanConflict(f"plan is {p['status']}")
    if approval(db, plan_id, p)["status"] != "APPROVED":
        raise PlanConflict("the plan changed since approval - approve it again")
    db.execute(text("UPDATE campaign.plans SET status = 'ACTIVE', updated_at = now() WHERE id = :id"), {"id": plan_id})
    db.execute(text("UPDATE campaign.schedules SET status = 'ACTIVE', is_active = true, updated_at = now() "
                    "WHERE plan_id = :id AND status = 'DISABLED'"), {"id": plan_id})
    db.commit()
    for r in _plan_runs(db, plan_id, ("PAUSED",)):
        if r.status_reason != PLAN_PAUSED:
            continue
        if campaign_hours.is_open(db):
            try:
                resume_run(db, r.id, actor_id)
                continue
            except Exception:  # noqa: BLE001 - left for the scheduler
                db.rollback()
        db.execute(text("UPDATE campaign.campaign_runs SET status_reason = :w WHERE id = :id"),
                   {"w": WINDOW_CLOSED, "id": r.id})
        db.commit()


def cancel_plan(db: Session, plan_id: int, actor_id: int | None) -> None:
    from app.services.dispatch_service import stop_run

    _editable(db, plan_id)
    db.execute(text("UPDATE campaign.plans SET status = 'CANCELLED', updated_at = now() WHERE id = :id"),
               {"id": plan_id})
    db.execute(text("UPDATE campaign.schedules SET status = 'CANCELLED', is_active = false, updated_at = now() "
                    "WHERE plan_id = :id AND status IN ('ACTIVE','DISABLED')"), {"id": plan_id})
    db.commit()
    for r in _plan_runs(db, plan_id, ("PENDING", "AUDIENCE_GENERATING", "READY", "SCHEDULED", "RUNNING", "PAUSED")):
        stop_run(db, r.id, actor_id)
        db.commit()


def duplicate_plan(db: Session, plan_id: int, name: str | None, start_date: date | None,
                   actor_id: int | None) -> int:
    p = _plan_row(db, plan_id)
    shift = (start_date - p["start_date"]) if start_date else timedelta(0)
    new_id = create_plan(db, {"name": name or f"{p['name']} (copy)", "description": p["description"],
                              "start_date": p["start_date"] + shift,
                              "end_date": p["end_date"] + shift if p["end_date"] else None,
                              "recurrence": p["recurrence"]}, actor_id)
    np = _plan_row(db, new_id)
    for e in _entries(db, plan_id):
        out = entry_out(e)
        if out["date"]:
            out["date"] = (date.fromisoformat(out["date"]) + shift).isoformat()
        f = _entry_fields(db, np, out)
        db.execute(text("""
            INSERT INTO campaign.schedules (campaign_id, plan_id, schedule_type, run_date, weekdays, month_days,
                start_date, end_date, window_start, window_end, priority, daily_target, continue_next_window,
                catch_up_missed, status, is_active, created_by)
            VALUES (:campaign_id, :plan_id, :schedule_type, :run_date, :weekdays, :month_days, :start_date, :end_date,
                    :window_start, :window_end, :priority, :daily_target, :continue_next_window, false, 'DISABLED',
                    false, :u)"""), {**f, "plan_id": new_id, "u": actor_id})
    return new_id


def complete_finished_plans(db: Session, today: date) -> int:
    return db.execute(text("""
        UPDATE campaign.plans p SET status = 'COMPLETED', updated_at = now()
        WHERE p.status = 'ACTIVE' AND p.end_date IS NOT NULL AND p.end_date < :t
          AND NOT EXISTS (SELECT 1 FROM campaign.schedules s JOIN campaign.campaign_runs r ON r.schedule_id = s.id
                          WHERE s.plan_id = p.id
                            AND r.status IN ('PENDING','AUDIENCE_GENERATING','READY','SCHEDULED','RUNNING','PAUSED'))
    """), {"t": today}).rowcount


# --- calendar ----------------------------------------------------------------


_LIVE = ("PLANNED", "BLOCKED", "RUNNING", "PAUSED")  # counted for capacity / frequency planning
_RUN_STATUS = {"PENDING": "PLANNED", "AUDIENCE_GENERATING": "PLANNED", "READY": "PLANNED", "SCHEDULED": "PLANNED",
               "RUNNING": "RUNNING", "PAUSED": "PAUSED", "COMPLETED": "COMPLETED", "FAILED": "FAILED",
               "STOPPED": "CANCELLED", "CANCELLED": "CANCELLED"}


def _estimate(db: Session, c: Campaign, daily_target: int | None) -> int | None:
    if daily_target:
        return int(daily_target)
    if c.zone_quota_mode == "PERCENT":
        return c.daily_target
    n = db.execute(text("SELECT sum(allocation_value) FROM campaign.campaign_zone_allocations WHERE campaign_id = :c"),
                   {"c": c.id}).scalar()
    return int(n) if n is not None else None


def calendar(db: Session, start: date, end: date, *, plan_id: int | None = None) -> dict:
    if end < start:
        raise PlanError("to is before from")
    if (end - start).days > 92:
        raise PlanError("the calendar range is limited to 93 days")
    from app.services.campaign_service import approval_state

    scheds = [dict(r) for r in db.execute(text("""
        SELECT s.*, p.name AS plan_name, p.status AS plan_status
        FROM campaign.schedules s LEFT JOIN campaign.plans p ON p.id = s.plan_id
        WHERE s.status IN ('ACTIVE','DISABLED','COMPLETED') AND (CAST(:pid AS bigint) IS NULL OR s.plan_id = :pid)
          AND (p.id IS NULL OR p.status NOT IN ('CANCELLED'))
        ORDER BY s.priority, s.id"""), {"pid": plan_id}).mappings()]
    tps = dict(db.execute(text("SELECT channel, tps_allocation FROM campaign.channel_configs")).all())
    runs = {(r.campaign_id, r.run_date): r for r in db.execute(text("""
        SELECT id, campaign_id, run_date, status, schedule_id FROM campaign.campaign_runs
        WHERE run_date BETWEEN :a AND :b"""), {"a": start, "b": end}).all()}
    execs = {}
    for r in db.execute(text("""SELECT schedule_id, planned_date, action, detail FROM campaign.schedule_executions
                                WHERE planned_date BETWEEN :a AND :b ORDER BY created_at"""), {"a": start, "b": end}):
        execs.setdefault((r.schedule_id, r.planned_date), []).append(r)
    plan_ok: dict[int, tuple[bool, str]] = {}
    today = datetime.now(campaign_hours.TZ).date()
    occ, cap = [], {}
    camp_cache: dict[int, tuple] = {}
    for s in scheds:
        if s["campaign_id"] not in camp_cache:
            c = db.get(Campaign, s["campaign_id"])
            camp_cache[c.id] = (c, approval_state(db, c))
        c, ast = camp_cache[s["campaign_id"]]
        if s["plan_id"] and s["plan_id"] not in plan_ok:
            plan_ok[s["plan_id"]] = is_executable(db, s["plan_id"])
        est = _estimate(db, c, s["daily_target"])
        chans = list(c.channels or [])
        minutes = None
        if est:
            minutes = round(max(est / max(float(tps.get(ch) or 1), 1.0) for ch in chans) / 60, 1) if chans else None
        d = start
        while d <= end:
            if cal.is_due(s, d):
                warnings = []
                if s["plan_id"] and not plan_ok[s["plan_id"]][0]:
                    warnings.append(plan_ok[s["plan_id"]][1])
                if not ast["approved"]:
                    warnings.append("campaign changed since approval" if ast["changed_since_approval"]
                                    else "campaign not approved")
                run = runs.get((c.id, d))
                ex = execs.get((s["id"], d), [])
                if run is not None and run.schedule_id in (s["id"], None):
                    status = _RUN_STATUS.get(run.status, "PLANNED")
                elif any(e.action.startswith("SKIPPED") for e in ex):
                    status = "SKIPPED"
                    warnings.append(next(e.detail or e.action for e in ex if e.action.startswith("SKIPPED")))
                elif d < today:
                    status = "SKIPPED"
                elif s["status"] == "COMPLETED" or warnings or s["status"] == "DISABLED":
                    status = "BLOCKED" if warnings or s["status"] == "DISABLED" else "PLANNED"
                    if s["status"] == "DISABLED" and not warnings:
                        warnings.append("schedule disabled")
                else:
                    status = "PLANNED"
                occ.append({"date": d.isoformat(), "window_start": s["window_start"].strftime("%H:%M"),
                            "window_end": s["window_end"].strftime("%H:%M"), "plan_id": s["plan_id"],
                            "plan_name": s["plan_name"], "entry_id": s["id"] if s["plan_id"] else None,
                            "schedule_id": s["id"], "campaign_id": c.id, "campaign_name": c.name, "channels": chans,
                            "campaign_type": c.campaign_type or "GENERAL", "intent": c.intent or "ACQUISITION",
                            "priority": s["priority"], "status": status, "run_id": run.id if run else None,
                            "estimated_audience": est, "estimated_minutes": minutes, "warnings": warnings,
                            "_base": c.base_id})
                if status in _LIVE and est:
                    cap[d] = cap.get(d, 0) + est * len(chans)
            d += timedelta(days=1)
    # Same campaign twice on a day (plan + standalone schedule): only one run can exist.
    seen: dict[tuple, int] = {}
    for o in occ:
        k = (o["campaign_id"], o["date"])
        seen[k] = seen.get(k, 0) + 1
    by_base: dict[int, list[date]] = {}
    for o in occ:
        if o["status"] in _LIVE:
            by_base.setdefault(o["_base"], []).append(date.fromisoformat(o["date"]))
    for o in occ:
        if seen[(o["campaign_id"], o["date"])] > 1:
            o["warnings"].append("campaign planned twice this day; only one run per campaign per day executes")
        d0 = date.fromisoformat(o["date"])
        near = sum(1 for x in by_base.get(o.pop("_base"), []) if abs((x - d0).days) < 7)
        if near > 2:
            o["warnings"].append(f"{near} runs reach the same customer base within 7 days; the frequency cap "
                                 "(2 per customer per 7 days) will exclude customers already contacted twice")
    capacity_per_s = sum(float(v or 0) for v in tps.values())
    daily_capacity = int(capacity_per_s * HOURS_SECONDS)
    capacity = []
    d = start
    while d <= end:
        capacity.append({"date": d.isoformat(), "planned_messages": cap.get(d, 0), "daily_capacity": daily_capacity})
        d += timedelta(days=1)
    for o in occ:
        planned = cap.get(date.fromisoformat(o["date"]), 0)
        if daily_capacity and planned > daily_capacity and o["status"] in ("PLANNED", "BLOCKED"):
            o["warnings"].append("planned volume exceeds the day's sending capacity; lower-priority runs carry over")
    occ.sort(key=lambda o: (o["date"], o["window_start"], o["priority"]))
    return {"occurrences": occ, "capacity": capacity,
            "campaign_hours": {"opens": campaign_hours.OPEN.strftime("%H:%M"),
                               "closes": campaign_hours.CLOSE.strftime("%H:%M"), "timezone": campaign_hours.TZ_NAME}}

