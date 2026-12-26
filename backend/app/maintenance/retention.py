"""Retention / archival mechanism (Phase 4) - DISABLED until the data
retention policy is approved.

Policy lives in campaign.system_settings['retention']
({"enabled": false, "messages_days": 400, "events_days": 180}, seeded by
migration 0015). While disabled, run() only REPORTS what a policy would
affect (dry run) - it never deletes.

When enabled (after approval), it:
* drops whole weekly campaign.events partitions entirely older than
  events_days whose events are all published (detach + drop - no row-level
  delete, no bloat);
* never touches messages, message_attempts, audit_logs, cooldown_state or
  anything outside the campaign schema. Message/attempt archival needs an
  approved export target first; until then those are reported only.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.core.logging import get_logger

logger = get_logger(component="retention")


def _policy(conn) -> dict:
    v = conn.execute(text("SELECT value FROM campaign.system_settings WHERE key = 'retention'")).scalar()
    return {"enabled": False, "messages_days": 400, "events_days": 180, **(v or {})}


def _old_event_partitions(conn, cutoff: date) -> list[str]:
    rows = conn.execute(text("""
        SELECT c.relname, pg_get_expr(c.relpartbound, c.oid) AS bound
        FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
        WHERE i.inhparent = 'campaign.events'::regclass
    """)).all()
    out = []
    for name, bound in rows:
        # FOR VALUES FROM ('2026-01-05 ...') TO ('2026-01-12 ...')
        try:
            upper = bound.split("TO ('", 1)[1][:10]
        except IndexError:
            continue
        if date.fromisoformat(upper) <= cutoff:
            out.append(name)
    return sorted(out)


def run(engine: Engine, today: date | None = None) -> dict:
    today = today or date.today()
    with engine.connect() as conn:
        pol = _policy(conn)
        ev_cutoff = today - timedelta(days=int(pol["events_days"]))
        msg_cutoff = today - timedelta(days=int(pol["messages_days"]))
        parts = _old_event_partitions(conn, ev_cutoff)
        msgs = conn.execute(text("""
            SELECT count(*) FROM campaign.messages m JOIN campaign.campaign_runs r ON r.id = m.campaign_run_id
            WHERE r.run_date < :d AND r.status IN ('COMPLETED','CANCELLED','FAILED')
        """), {"d": msg_cutoff}).scalar()
        report = {"enabled": bool(pol["enabled"]), "events_cutoff": ev_cutoff.isoformat(),
                  "event_partitions_eligible": parts, "messages_cutoff": msg_cutoff.isoformat(),
                  "messages_eligible_report_only": msgs, "dropped": []}
        if not pol["enabled"]:
            logger.info("retention.disabled_dry_run", **{k: v for k, v in report.items() if k != "dropped"})
            conn.rollback()
            return report
        conn.execute(text("SET LOCAL lock_timeout = '3s'"))
        for p in parts:
            unpublished = conn.execute(text(f'SELECT count(*) FROM campaign."{p}" WHERE published_at IS NULL')).scalar()
            if unpublished:
                logger.warning("retention.partition_has_unpublished", partition=p, n=unpublished)
                continue
            conn.execute(text(f'ALTER TABLE campaign.events DETACH PARTITION campaign."{p}"'))
            conn.execute(text(f'DROP TABLE campaign."{p}"'))
            report["dropped"].append(p)
        conn.commit()
        logger.info("retention.applied", dropped=report["dropped"])
        return report
