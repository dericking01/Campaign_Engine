"""Operational reports, CSV exports and the dashboard summary (Phase 4).

Definitions (unchanged from the analytics module, see docs/decisions.md):

* "accepted"  = the gateway accepted the submission (message SENT). It is
  NOT handset delivery - the engine has no delivery receipts.
* "ambiguous" = FAILED_UNCONFIRMED: the gateway may or may not have
  accepted it; never retried blindly (reconciliation workflow).
* engagement  = audience members with chatbot / provider activity in the
  window - a correlation with the campaign, not proof it caused it.

All queries aggregate in Postgres and are scoped to one run's messages
partition; MSISDNs never appear except in the per-message export for
roles with customer:pii_view.
"""

from __future__ import annotations

import csv
import io
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import require_action
from app.core.permissions import Action
from app.models.user import User
from app.services.audit import write_audit_log

router = APIRouter(tags=["reports"])

TERMINAL = ("SENT", "DEAD", "FAILED_UNCONFIRMED", "CANCELLED", "SUPPRESSED", "FAILED")
PENDING = ("CREATED", "QUEUED", "SUBMITTING", "RETRYING")


def _run_or_404(db: Session, run_id: int) -> dict:
    row = db.execute(text("""
        SELECT r.id, r.campaign_id, c.name AS campaign_name, r.run_date, r.status, r.status_reason, r.trigger,
               r.schedule_id, r.started_at, r.completed_at, r.paused_at, r.created_at
        FROM campaign.campaign_runs r JOIN campaign.campaigns c ON c.id = r.campaign_id WHERE r.id = :id
    """), {"id": run_id}).mappings().first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    return dict(row)


def run_report_data(db: Session, run_id: int) -> dict:
    run = _run_or_404(db, run_id)
    by_status = {r.status: r.n for r in db.execute(text(
        "SELECT status, count(*) AS n FROM campaign.messages WHERE campaign_run_id = :id GROUP BY status"),
        {"id": run_id})}
    by_channel: dict[str, dict[str, int]] = {}
    for r in db.execute(text("SELECT channel, status, count(*) AS n FROM campaign.messages "
                             "WHERE campaign_run_id = :id GROUP BY channel, status"), {"id": run_id}):
        by_channel.setdefault(r.channel, {})[r.status] = r.n
    suppression = {r.reason or "UNKNOWN": r.n for r in db.execute(text(
        "SELECT suppression_reason AS reason, count(*) AS n FROM campaign.messages "
        "WHERE campaign_run_id = :id AND status = 'SUPPRESSED' GROUP BY 1"), {"id": run_id})}
    failures = {r.err or "UNKNOWN": r.n for r in db.execute(text("""
        SELECT LEFT(COALESCE(last_error, last_outcome), 80) AS err, count(*) AS n FROM campaign.messages
        WHERE campaign_run_id = :id AND status IN ('DEAD','FAILED_UNCONFIRMED','FAILED') GROUP BY 1
        ORDER BY 2 DESC LIMIT 20"""), {"id": run_id})}
    # Zone breakdown: the audience member's zone (eligible audience only).
    by_zone: dict[str, dict[str, int]] = {}
    for r in db.execute(text("""
        SELECT COALESCE(a.zone, 'UNASSIGNED') AS zone, m.status, count(*) AS n
        FROM campaign.messages m
        JOIN campaign.audience_members a ON a.campaign_run_id = m.campaign_run_id
             AND a.customer_msisdn = m.customer_msisdn AND a.eligible
        WHERE m.campaign_run_id = :id GROUP BY 1, 2
    """), {"id": run_id}):
        by_zone.setdefault(r.zone, {})[r.status] = r.n
    attempts = {r.outcome or "IN_FLIGHT": r.n for r in db.execute(text(
        "SELECT outcome, count(*) AS n FROM campaign.message_attempts WHERE campaign_run_id = :id GROUP BY 1"),
        {"id": run_id})}
    audience = db.execute(text("""
        SELECT count(*) FILTER (WHERE eligible) AS eligible, count(*) FILTER (WHERE NOT eligible) AS excluded
        FROM campaign.audience_members WHERE campaign_run_id = :id"""), {"id": run_id}).mappings().one()
    exclusions = {r.reason or "UNKNOWN": r.n for r in db.execute(text(
        "SELECT exclusion_reason AS reason, count(*) AS n FROM campaign.audience_members "
        "WHERE campaign_run_id = :id AND NOT eligible GROUP BY 1"), {"id": run_id})}
    recon = {r.decision: r.n for r in db.execute(text(
        "SELECT decision, count(*) AS n FROM campaign.message_reconciliations WHERE campaign_run_id = :id "
        "GROUP BY 1"), {"id": run_id})}

    total = sum(by_status.values())
    done = sum(n for s, n in by_status.items() if s in TERMINAL)
    remaining = sum(n for s, n in by_status.items() if s in PENDING)
    tps_60 = db.execute(text("""
        SELECT count(*) / 60.0 FROM campaign.message_attempts
        WHERE campaign_run_id = :id AND attempted_at > now() - interval '60 seconds'"""), {"id": run_id}).scalar()
    tps_60 = float(tps_60 or 0)
    duration = None
    if run["started_at"]:
        end = run["completed_at"] or db.execute(text("SELECT now()")).scalar()
        duration = (end - run["started_at"]).total_seconds()
    sent = by_status.get("SENT", 0)
    attempted = sent + by_status.get("DEAD", 0) + by_status.get("FAILED_UNCONFIRMED", 0)
    return {
        "run": run,
        "audience": {**dict(audience), "exclusions": exclusions},
        "messages_total": total, "messages_terminal": done, "messages_remaining": remaining,
        "progress_pct": round(100 * done / total, 2) if total else 0.0,
        "by_status": by_status, "by_channel": by_channel, "by_zone": by_zone,
        "suppression_reasons": suppression, "failure_reasons": failures,
        "gateway_attempts": attempts, "reconciliations": recon,
        "gateway_accepted": sent,
        "gateway_acceptance_rate": round(sent / attempted, 4) if attempted else None,
        "ambiguous": by_status.get("FAILED_UNCONFIRMED", 0),
        "current_tps_60s": round(tps_60, 2),
        "eta_seconds": round(remaining / tps_60) if run["status"] == "RUNNING" and tps_60 > 0 else None,
        "duration_seconds": duration,
        "avg_tps": round(attempted / duration, 2) if duration else None,
        "definitions": {
            "gateway_accepted": "accepted by the SMS gateway (not handset delivery)",
            "ambiguous": "FAILED_UNCONFIRMED - acceptance unknown; reconcile, never blindly retry",
        },
    }


@router.get("/reports/runs/{run_id}", dependencies=[Depends(require_action(Action.REPORTS_VIEW))])
def run_report(run_id: int, db: Session = Depends(get_db)) -> dict:
    return run_report_data(db, run_id)


@router.get("/reports/runs/{run_id}/engagement", dependencies=[Depends(require_action(Action.REPORTS_VIEW))])
def run_engagement(run_id: int, days: int = Query(7, ge=1, le=60), db: Session = Depends(get_db)) -> dict:
    """Chatbot and provider engagement of the run's audience in a
    configurable window [run start, run start + days] - recomputed on
    request. Correlation only: activity in the window is not proof the
    campaign caused it."""
    from app.analytics.engagement import compute_chat_engagement, compute_provider_engagement

    run = _run_or_404(db, run_id)
    start = run["started_at"]
    if start is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "run has not started")
    end = min(start + timedelta(days=days), db.execute(text("SELECT now()")).scalar())
    size = db.execute(text("SELECT count(*) FROM campaign.audience_members WHERE campaign_run_id = :id AND eligible"),
                      {"id": run_id}).scalar()
    return {
        "run_id": run_id, "window_start": start, "window_end": end, "window_days": days,
        "chat": compute_chat_engagement(db, None, start, end, audience_run_id=run_id),
        "provider": compute_provider_engagement(db, None, start, end, audience_run_id=run_id, audience_size=size),
        "note": "correlation, not causation",
    }


@router.get("/reports/campaigns", dependencies=[Depends(require_action(Action.REPORTS_VIEW))])
def campaigns_report(days: int = Query(30, ge=1, le=400), db: Session = Depends(get_db)) -> list[dict]:
    """Per-campaign totals over the last `days` days of runs."""
    rows = db.execute(text("""
        WITH runs AS (
            SELECT r.id, r.campaign_id FROM campaign.campaign_runs r
            WHERE r.run_date >= (now() AT TIME ZONE 'Africa/Dar_es_Salaam')::date - :d)
        SELECT c.id AS campaign_id, c.name, c.status, c.approval_status, c.automation_enabled,
               count(DISTINCT runs.id) AS runs,
               count(m.id) FILTER (WHERE m.status = 'SENT') AS accepted,
               count(m.id) FILTER (WHERE m.status = 'DEAD') AS failed,
               count(m.id) FILTER (WHERE m.status = 'FAILED_UNCONFIRMED') AS ambiguous,
               count(m.id) FILTER (WHERE m.status = 'SUPPRESSED') AS suppressed,
               count(m.id) FILTER (WHERE m.status = 'CANCELLED') AS cancelled,
               count(m.id) AS messages
        FROM campaign.campaigns c
        LEFT JOIN runs ON runs.campaign_id = c.id
        LEFT JOIN campaign.messages m ON m.campaign_run_id = runs.id
        GROUP BY c.id ORDER BY c.id DESC
    """), {"d": days}).mappings().all()
    return [dict(r) for r in rows]


@router.get("/reports/campaigns/{campaign_id}/runs", dependencies=[Depends(require_action(Action.REPORTS_VIEW))])
def campaign_runs_report(campaign_id: int, db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(text("""
        SELECT r.id AS run_id, r.run_date, r.status, r.trigger, r.started_at, r.completed_at,
               count(m.id) AS messages,
               count(m.id) FILTER (WHERE m.status = 'SENT') AS accepted,
               count(m.id) FILTER (WHERE m.status = 'DEAD') AS failed,
               count(m.id) FILTER (WHERE m.status = 'FAILED_UNCONFIRMED') AS ambiguous,
               count(m.id) FILTER (WHERE m.status = 'SUPPRESSED') AS suppressed
        FROM campaign.campaign_runs r LEFT JOIN campaign.messages m ON m.campaign_run_id = r.id
        WHERE r.campaign_id = :c GROUP BY r.id ORDER BY r.run_date DESC, r.id DESC LIMIT 400
    """), {"c": campaign_id}).mappings().all()
    return [dict(r) for r in rows]


def _csv(rows: list[list], header: list[str], filename: str) -> StreamingResponse:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/reports/runs/{run_id}/export.csv")
def export_run(run_id: int, kind: str = Query("summary", pattern="^(summary|zones|messages)$"),
               db: Session = Depends(get_db),
               current_user: User = Depends(require_action(Action.REPORTS_EXPORT))) -> StreamingResponse:
    """summary: status x channel; zones: zone x status; messages: one row per
    message (MSISDN masked unless the role has customer:pii_view). Audited."""
    from app.api.routers.messages import _can_view_pii, _msisdn

    rep = run_report_data(db, run_id)
    write_audit_log(db, actor_id=current_user.id, action="report.export", entity_type="campaign_run",
                    entity_id=str(run_id), new_value={"kind": kind})
    db.commit()
    if kind == "summary":
        rows = [[ch, s, n] for ch, d in sorted(rep["by_channel"].items()) for s, n in sorted(d.items())]
        return _csv(rows, ["channel", "status", "count"], f"run_{run_id}_summary.csv")
    if kind == "zones":
        rows = [[z, s, n] for z, d in sorted(rep["by_zone"].items()) for s, n in sorted(d.items())]
        return _csv(rows, ["zone", "status", "count"], f"run_{run_id}_zones.csv")
    pii = _can_view_pii(db, current_user)
    res = db.execute(text("""
        SELECT m.id, m.customer_msisdn, m.channel, m.status, m.attempt_count, m.suppression_reason, m.updated_at
        FROM campaign.messages m WHERE m.campaign_run_id = :id ORDER BY m.id LIMIT 2000000
    """), {"id": run_id})
    rows = [[r.id, _msisdn(r.customer_msisdn, pii), r.channel, r.status, r.attempt_count,
             r.suppression_reason or "", r.updated_at.isoformat() if r.updated_at else ""] for r in res]
    return _csv(rows, ["message_id", "msisdn", "channel", "status", "attempts", "suppression_reason", "updated_at"],
                f"run_{run_id}_messages.csv")


@router.get("/reports/campaigns/export.csv")
def export_campaigns(days: int = Query(30, ge=1, le=400), db: Session = Depends(get_db),
                     current_user: User = Depends(require_action(Action.REPORTS_EXPORT))) -> StreamingResponse:
    data = campaigns_report(days, db)
    keys = ["campaign_id", "name", "status", "approval_status", "automation_enabled", "runs", "messages",
            "accepted", "failed", "ambiguous", "suppressed", "cancelled"]
    write_audit_log(db, actor_id=current_user.id, action="report.export", entity_type="campaigns",
                    entity_id="all", new_value={"days": days})
    db.commit()
    return _csv([[d[k] for k in keys] for d in data], keys, f"campaigns_{days}d.csv")


def _hours(db: Session) -> dict:
    from app.api.routers.system import _campaign_hours_status

    return _campaign_hours_status(db)


@router.get("/dashboard/summary", dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))])
def dashboard_summary(db: Session = Depends(get_db)) -> dict:
    """Everything the portal dashboard shows, from real data, one call."""
    from app.observability.snapshot import outbox, projection, throughput, workers
    from app.services import scheduling as cal
    from app.services.settings_service import automation_now, get_setting

    now = automation_now(db)
    today = now.astimezone(cal.tz_of({})).date()
    runs_today = [dict(r) for r in db.execute(text("""
        SELECT r.id, r.campaign_id, c.name AS campaign_name, r.status, r.trigger, r.started_at, r.completed_at
        FROM campaign.campaign_runs r JOIN campaign.campaigns c ON c.id = r.campaign_id
        WHERE r.run_date = :d OR r.status IN ('RUNNING','PAUSED','READY','AUDIENCE_GENERATING','PENDING')
        ORDER BY r.id DESC LIMIT 50
    """), {"d": today}).mappings()]
    counts_today = db.execute(text("""
        SELECT count(*) FILTER (WHERE m.status = 'SENT') AS accepted,
               count(*) FILTER (WHERE m.status IN ('CREATED','QUEUED','SUBMITTING','RETRYING')) AS pending,
               count(*) FILTER (WHERE m.status = 'SUPPRESSED') AS suppressed,
               count(*) FILTER (WHERE m.status IN ('DEAD','FAILED')) AS failed,
               count(*) FILTER (WHERE m.status = 'FAILED_UNCONFIRMED') AS ambiguous,
               count(*) AS total
        FROM campaign.messages m JOIN campaign.campaign_runs r ON r.id = m.campaign_run_id
        WHERE r.run_date = :d
    """), {"d": today}).mappings().one()
    audience_today = db.execute(text("""
        SELECT count(*) FROM campaign.audience_members a JOIN campaign.campaign_runs r ON r.id = a.campaign_run_id
        WHERE r.run_date = :d AND a.eligible"""), {"d": today}).scalar()
    scheds = [dict(r) for r in db.execute(text("""
        SELECT s.id, s.campaign_id, c.name AS campaign_name, s.schedule_type, s.run_date, s.weekdays, s.start_date,
               s.end_date, s.window_start, s.window_end, s.timezone, s.status, c.automation_enabled,
               c.approval_status
        FROM campaign.schedules s JOIN campaign.campaigns c ON c.id = s.campaign_id
        WHERE s.status = 'ACTIVE' AND c.archived_at IS NULL
    """)).mappings()]
    upcoming = []
    for s in scheds:
        nxt = cal.next_planned_dates(s, 1, today)
        if nxt:
            upcoming.append({"schedule_id": s["id"], "campaign_id": s["campaign_id"],
                             "campaign_name": s["campaign_name"], "next_date": nxt[0],
                             "window": f"{s['window_start']:%H:%M}-{s['window_end']:%H:%M}",
                             "authorised": bool(s["automation_enabled"]) and s["approval_status"] == "APPROVED"})
    upcoming.sort(key=lambda u: u["next_date"])
    status_counts = {r.status: r.n for r in db.execute(text(
        "SELECT status, count(*) AS n FROM campaign.campaign_runs WHERE run_date >= :d - 30 GROUP BY status"),
        {"d": today})}
    alerts = [dict(r) for r in db.execute(text("""
        SELECT id, alert_key, severity, summary, first_seen_at, last_seen_at FROM campaign.alerts
        WHERE resolved_at IS NULL ORDER BY severity, first_seen_at""")).mappings()]
    unreconciled = db.execute(text("""
        SELECT count(*) FROM campaign.messages m
        JOIN campaign.campaign_runs r ON r.id = m.campaign_run_id
        WHERE r.run_date >= :d - 30 AND m.status = 'FAILED_UNCONFIRMED'
          AND NOT EXISTS (SELECT 1 FROM campaign.message_reconciliations rc
                          WHERE rc.message_id = m.id AND rc.campaign_run_id = m.campaign_run_id)
    """), {"d": today}).scalar()
    try:
        tp, wk = throughput(db), workers()
    except Exception as exc:  # noqa: BLE001 - Redis down: show DB-side state
        tp, wk = {"error": type(exc).__name__}, []
    result = {
        "automation_clock": now.isoformat(), "today": today.isoformat(),
        "switches": {"automation_enabled": bool(get_setting(db, "automation_enabled", False)),
                     "dispatch_enabled": bool(get_setting(db, "dispatch_enabled", False))},
        "runs_today": runs_today, "run_status_counts_30d": status_counts,
        "messages_today": dict(counts_today), "audience_today": audience_today,
        "scheduled": upcoming[:20], "next_execution": upcoming[0] if upcoming else None,
        "throughput": tp, "workers": wk, "projection_freshness": projection(db), "outbox": outbox(db),
        "open_alerts": alerts, "unreconciled_ambiguous_30d": unreconciled,
        "campaign_hours": _hours(db),
    }
    db.rollback()
    return result
