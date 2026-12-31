"""Autonomous campaign scheduler (Phase 3) - one tick, run by worker-rotation
every AUTOMATION_TICK_SECONDS under a Postgres advisory lock (one tick in
the whole cluster at a time, safe with any number of replicas).

Per ACTIVE schedule of an approved, automation-authorised campaign, on
its due dates (Africa/Dar_es_Salaam):

    prepare  window_start - prepare_minutes_before: refresh the subscriber
             projection, create the run (audience generation + rotation run
             in worker-audience exactly as for a manual run)
    start    inside the window, a READY run of today is started (the same
             request_run_start a person uses: approval hash, freshness)
    pause    at window close a RUNNING scheduled run is paused
             ("window closed"); at the next due window it is resumed
             (continue_next_window) or stopped
    missed   a run not created by window_start + grace is skipped (default)
             unless catch_up_missed; earlier days are never back-filled

Every decision is written once to schedule_executions
(UNIQUE(schedule_id, planned_date, action)) - which is also what makes a
tick idempotent and restart-safe: all state is in Postgres, none in memory.

Safety: automation never authorises anything. A campaign runs unattended
only if approved (unchanged since approval) AND automation_enabled was set
at approval time AND the master switch automation_enabled is on. A
scheduled run then passes every dispatch gate a manual run does
(dispatch_enabled switch, DND, subscription exclusion, cooldown,
rate limits). Window-close pausing is protective and runs even when the
master switch is off.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.campaigns import Campaign, CampaignRun
from app.services import scheduling as cal
from app.services.settings_service import automation_now, get_setting

logger = get_logger(component="automation")
settings = get_settings()

LOCK_KEY = 0x0CA3_A070  # pg advisory lock id of the scheduler tick
WINDOW_CLOSED = "window closed"


def record(db: Session, sched: dict, planned_date, action: str, run_id: int | None = None,
           detail: str | None = None, *, update: bool = False) -> bool:
    """Writes one decision; returns False if it was already recorded.
    update=True refreshes detail of a repeatable (deferred) decision."""
    conflict = ("DO UPDATE SET detail = EXCLUDED.detail, created_at = now()" if update else "DO NOTHING")
    res = db.execute(text(f"""
        INSERT INTO campaign.schedule_executions (schedule_id, campaign_id, planned_date, action, campaign_run_id, detail)
        VALUES (:s, :c, :d, :a, :r, :detail)
        ON CONFLICT (schedule_id, planned_date, action) {conflict}
    """), {"s": sched["id"], "c": sched["campaign_id"], "d": planned_date, "a": action, "r": run_id,
           "detail": detail})
    if res.rowcount:
        logger.info("automation.decision", schedule_id=sched["id"], campaign_id=sched["campaign_id"],
                    planned_date=str(planned_date), action=action, run_id=run_id, detail=detail)
    return bool(res.rowcount)


def _done(db: Session, sched: dict, d, action: str) -> bool:
    return db.execute(text("SELECT 1 FROM campaign.schedule_executions WHERE schedule_id = :s AND planned_date = :d "
                           "AND action = :a"), {"s": sched["id"], "d": d, "a": action}).first() is not None


def _schedules(db: Session) -> list[dict]:
    return [dict(r) for r in db.execute(text("""
        SELECT s.id, s.campaign_id, s.schedule_type, s.run_date, s.weekdays, s.month_days, s.start_date, s.end_date,
               s.window_start, s.window_end, s.timezone, s.prepare_minutes_before, s.continue_next_window,
               s.catch_up_missed, s.status, s.plan_id, s.priority, s.daily_target
        FROM campaign.schedules s LEFT JOIN campaign.plans p ON p.id = s.plan_id
        WHERE s.status = 'ACTIVE' AND (s.plan_id IS NULL OR p.status = 'ACTIVE')
        ORDER BY s.priority, s.id
    """)).mappings()]


def _sync_products(db: Session, codes: list[str]) -> list[str]:
    """Refreshes the subscriber projection of the campaign's exclusion
    products; returns the codes still stale afterwards."""
    from app.services import eligibility_service as elig
    from app.services.subscription_service import sync_subscriptions

    for code in codes:
        try:
            sync_subscriptions(db, code)
        except Exception as exc:  # noqa: BLE001 - recorded by the sync itself; we re-check freshness
            db.rollback()
            logger.warning("automation.sync_failed", product=code, error=str(exc)[:200])
    return list(elig.projection_freshness(db, codes).keys())


def pause_closed_windows(db: Session, now: datetime) -> int:
    """RUNNING scheduled runs outside their schedule's window -> PAUSED."""
    from app.services.dispatch_service import pause_run

    rows = db.execute(text("""
        SELECT r.id, r.run_date, s.id AS schedule_id, s.campaign_id, s.schedule_type, s.run_date AS s_run_date,
               s.weekdays, s.month_days, s.start_date, s.end_date, s.window_start, s.window_end, s.timezone,
               s.continue_next_window
        FROM campaign.campaign_runs r JOIN campaign.schedules s ON s.id = r.schedule_id
        WHERE r.status = 'RUNNING' AND r.trigger = 'SCHEDULE'
    """)).mappings().all()
    n = 0
    for r in rows:
        sched = {**dict(r), "id": r["schedule_id"], "run_date": r["s_run_date"]}
        if cal.in_window(sched, now) or cal.carry_over_window_open(sched, now):
            continue
        if pause_run(db, r["id"], None, reason=WINDOW_CLOSED):
            record(db, sched, r["run_date"], "PAUSED_WINDOW_CLOSED", r["id"])
            db.commit()
            n += 1
    return n


def pause_outside_campaign_hours(db: Session, now: datetime) -> int:
    """Mandatory campaign hours: every RUNNING run (manual or scheduled) is
    paused once 18:30 EAT is reached. Queued messages, audience reservations
    and rotation progress are kept; a manual run is resumed by an operator
    inside the next permitted window, a scheduled one by its continuation
    policy. Runs regardless of the automation switch."""
    from app.services import campaign_hours
    from app.services.dispatch_service import pause_run

    if campaign_hours.is_open_at(now):
        return 0
    ids = [r[0] for r in db.execute(text("SELECT id FROM campaign.campaign_runs WHERE status = 'RUNNING'"))]
    n = 0
    for rid in ids:
        if pause_run(db, rid, None, reason=campaign_hours.CLOSED_REASON):
            db.commit()
            n += 1
    if n:
        logger.warning("automation.paused_outside_campaign_hours", runs=n)
    return n


def _series_block(db: Session, campaign: Campaign, today) -> str | None:
    """A series sends one step per run, at least step_gap_days apart, and
    stops after its last step (no burst, no repeat)."""
    if campaign.campaign_type != "SERIES":
        return None
    steps = db.execute(text("SELECT count(DISTINCT variant_key) FROM campaign.campaign_variants "
                            "WHERE campaign_id = :c"), {"c": campaign.id}).scalar() or 0
    last = db.execute(text("""SELECT max(run_date) AS d, count(*) AS n FROM campaign.campaign_runs
                              WHERE campaign_id = :c AND started_at IS NOT NULL"""), {"c": campaign.id}).one()
    if last.n >= steps:
        return f"series complete ({steps} steps sent)"
    gap = int((campaign.series_config or {}).get("step_gap_days") or 1)
    if last.d is not None and (today - last.d).days < gap:
        return f"next series step due {last.d + timedelta(days=gap)} (gap {gap} days)"
    return None


def _handle_schedule(db: Session, sched: dict, now: datetime) -> None:
    from app.services import campaign_service as cs
    from app.services import dispatch_service as ds

    tz = cal.tz_of(sched)
    today = now.astimezone(tz).date()
    campaign = db.get(Campaign, sched["campaign_id"])

    finished = cal.is_finished(sched, today)
    if finished:
        # No due date left. A run paused at window close is either carried
        # on in the following windows (continue_next_window) or stopped;
        # the schedule completes once no run of it is still active (a
        # resumed carry-over that is RUNNING keeps it open, so it can be
        # paused and resumed again at the next window).
        carry = db.execute(text("""
            SELECT id, run_date, status, status_reason FROM campaign.campaign_runs
            WHERE schedule_id = :s AND run_date < :d AND status = ANY(:act)
            ORDER BY id LIMIT 1
        """), {"s": sched["id"], "d": today, "act": list(cs.ACTIVE_RUN_STATUSES)}).mappings().first()
        if (carry is not None and not sched["continue_next_window"] and carry["status"] == "PAUSED"
                and carry["status_reason"] == WINDOW_CLOSED):
            ds.stop_run(db, carry["id"], None)
            record(db, sched, today, "CARRYOVER_STOPPED", carry["id"], detail=f"run of {carry['run_date']}")
            db.commit()
            carry = None
        if carry is None:
            db.execute(text("UPDATE campaign.schedules SET status = 'COMPLETED', is_active = false, "
                            "updated_at = now() WHERE id = :id AND status = 'ACTIVE'"), {"id": sched["id"]})
            record(db, sched, today, "SCHEDULE_COMPLETED")
            db.commit()
            return
        # else: fall through; today's window belongs to the carry-over run.
    elif not cal.is_due(sched, today):
        return

    ws, we = cal.window_bounds(sched, today)
    prep_at = ws - timedelta(minutes=sched["prepare_minutes_before"])
    grace_end = ws + timedelta(minutes=settings.automation_missed_grace_minutes)
    if now < prep_at:
        return

    # Authorisation (re-checked every tick: a rejection/edit takes effect at once).
    # A plan entry is authorised by its plan's approval (bound by hash).
    try:
        if sched.get("plan_id"):
            from app.services import plan_service

            ok, why = plan_service.is_executable(db, sched["plan_id"])
            if not ok:
                raise cs.CampaignNotRunnable(why)
        if not campaign.automation_enabled:
            raise cs.CampaignNotRunnable("automation not authorised at approval")
        cs.assert_runnable(db, campaign)
    except cs.CampaignNotRunnable as exc:
        if now < we:
            record(db, sched, today, "SKIPPED_NOT_AUTHORISED", detail=str(exc), update=True)
            db.commit()
        return

    active = db.execute(text("""
        SELECT id, run_date, status, status_reason, schedule_id FROM campaign.campaign_runs
        WHERE campaign_id = :c AND status = ANY(:s) ORDER BY id LIMIT 1
    """), {"c": campaign.id, "s": list(cs.ACTIVE_RUN_STATUSES)}).mappings().first()

    # Carry-over from an earlier window (paused at window close).
    if active is not None and active["run_date"] < today and active["schedule_id"] == sched["id"]:
        if active["status"] == "PAUSED" and active["status_reason"] == WINDOW_CLOSED:
            if sched["continue_next_window"]:
                if ws <= now < we and record(db, sched, today, "CARRYOVER_RESUMED", active["id"],
                                             detail=f"run of {active['run_date']}"):
                    db.commit()
                    try:
                        ds.resume_run(db, active["id"], None)
                    except Exception as exc:  # noqa: BLE001
                        db.rollback()
                        record(db, sched, today, "RESUME_DEFERRED", active["id"], detail=str(exc)[:300],
                               update=True)
                        db.execute(text("DELETE FROM campaign.schedule_executions WHERE schedule_id = :s AND "
                                        "planned_date = :d AND action = 'CARRYOVER_RESUMED'"),
                                   {"s": sched["id"], "d": today})
                        db.commit()
                if record(db, sched, today, "SKIPPED_OVERLAP", active["id"],
                          detail=f"continuing the run of {active['run_date']}"):
                    db.commit()
                return  # today's window belongs to the carry-over run
            ds.stop_run(db, active["id"], None)
            record(db, sched, today, "CARRYOVER_STOPPED", active["id"], detail=f"run of {active['run_date']}")
            db.commit()
            active = None
    if finished:
        return  # a finished schedule never creates a run

    todays = db.execute(text("""
        SELECT id, status FROM campaign.campaign_runs WHERE campaign_id = :c AND run_date = :d
    """), {"c": campaign.id, "d": today}).mappings().first()

    # Create today's run.
    if todays is None:
        if now >= (we if sched["catch_up_missed"] else grace_end):
            if record(db, sched, today, "SKIPPED_MISSED",
                      detail=f"not prepared by {(we if sched['catch_up_missed'] else grace_end).isoformat()}"):
                db.commit()
            return
        if _done(db, sched, today, "RUN_CREATED"):
            return  # created earlier and since removed: never recreate
        if active is not None:
            record(db, sched, today, "SKIPPED_OVERLAP", active["id"],
                   detail=f"run {active['id']} ({active['status']}) still active")
            db.commit()
            return
        series_skip = _series_block(db, campaign, today)
        if series_skip:
            if record(db, sched, today, "SKIPPED_SERIES", detail=series_skip):
                db.commit()
            return
        stale = _sync_products(db, list(campaign.product_exclusion_codes or []))
        if stale:
            record(db, sched, today, "DEFERRED_STALE_PROJECTION", detail=",".join(stale), update=True)
            db.commit()
            return
        try:
            run = cs.create_run_and_request_audience(db, campaign.id, today, schedule_id=sched["id"],
                                                     trigger="SCHEDULE")
        except Exception as exc:  # noqa: BLE001 - e.g. a concurrent manual run
            db.rollback()
            record(db, sched, today, "SKIPPED_OVERLAP", detail=str(exc)[:300], update=True)
            db.commit()
            return
        record(db, sched, today, "RUN_CREATED", run.id)
        db.commit()
        return

    # Start today's run once audience generation made it READY and the window is open.
    if todays["status"] == "READY" and ws <= now < we and not _done(db, sched, today, "STARTED"):
        run = db.get(CampaignRun, todays["id"])
        if run.trigger != "SCHEDULE":
            return  # a manual run of today is the operator's to start
        try:
            ds.request_run_start(db, todays["id"], None)
        except Exception as exc:  # noqa: BLE001 - stale projection etc.: retried next tick
            db.rollback()
            if "stale" in str(exc).lower():
                _sync_products(db, list(campaign.product_exclusion_codes or []))
            record(db, sched, today, "START_DEFERRED", todays["id"], detail=str(exc)[:300], update=True)
            db.commit()
            return
        record(db, sched, today, "STARTED", todays["id"])
        db.commit()


def run_tick(engine) -> dict:
    """One scheduler pass. A session-level advisory lock on a dedicated
    connection spans the whole pass (a transaction-level lock would be
    released by the per-decision commits). Returns a summary."""
    from sqlalchemy.orm import Session as _S

    with engine.connect() as conn:
        if not conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}).scalar():
            conn.rollback()
            return {"skipped": "another tick in progress"}
        conn.commit()
        try:
            with _S(bind=engine) as db:
                return _tick_body(db)
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
            conn.commit()


def _tick_body(db: Session) -> dict:
    now = automation_now(db)
    enabled = bool(get_setting(db, "automation_enabled", False))
    paused = pause_closed_windows(db, now)
    paused += pause_outside_campaign_hours(db, now)
    handled = 0
    if enabled:
        for sched in _schedules(db):
            try:
                _handle_schedule(db, sched, now)
                handled += 1
            except Exception:  # noqa: BLE001
                db.rollback()
                logger.exception("automation.schedule_failed", schedule_id=sched["id"])
    from app.services import plan_service

    plan_service.complete_finished_plans(db, now.astimezone(cal.tz_of({})).date())
    db.commit()
    return {"now": now.isoformat(), "automation_enabled": enabled, "paused_window_closed": paused,
            "schedules_evaluated": handled}
