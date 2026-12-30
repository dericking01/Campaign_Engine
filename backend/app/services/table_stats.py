"""Keeps planner statistics fresh for the audience queries.

Audience selection is one large statement per zone, and Postgres fixes its
plan when the statement starts. If the exclusion tables changed a lot since
they were last analysed (a bulk delete, a large run's reservations), the plan
can be badly wrong and the statement runs for many minutes instead of
seconds (run 5, 2026-12-30). Autovacuum catches up eventually, but not
necessarily before the next run starts. So before a run selects its audience
it re-analyses any of these tables whose modifications since the last
analyse exceed a share of its rows.

ANALYZE reads a sample (about a second on these tables), only takes a
SHARE UPDATE EXCLUSIVE lock, which does not block reads or writes, and only
touches campaign-schema tables the engine owns. Never fatal: on a lock
timeout or error the run continues with the existing statistics.
"""
from __future__ import annotations

import time

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.logging import get_logger

logger = get_logger()

# Tables the audience classification joins (base_members and audience_members
# are partitioned; their partitions are analysed by autovacuum).
AUDIENCE_TABLES = ("cooldown_state", "contact_frequency", "rotation_members", "dnd_records",
                   "customer_subscription_state")
STALE_SHARE = 0.10   # re-analyse past 10 % of rows modified since the last analyse
MIN_CHANGES = 20_000  # ignore small tables and small changes


def stale_tables(db: Session, tables=AUDIENCE_TABLES) -> list[dict]:
    rows = db.execute(text("""
        SELECT relname, n_live_tup, n_mod_since_analyze
        FROM pg_stat_user_tables WHERE schemaname = 'campaign' AND relname = ANY(:t)
    """), {"t": list(tables)}).mappings().all()
    return [dict(r) for r in rows
            if r["n_mod_since_analyze"] >= MIN_CHANGES
            and r["n_mod_since_analyze"] > STALE_SHARE * max(int(r["n_live_tup"]), 1)]


def refresh_if_stale(db: Session, tables=AUDIENCE_TABLES) -> list[str]:
    """Analyses stale tables, each in its own short transaction. Returns the
    tables analysed. Commits: call it before the caller opens its own work."""
    done: list[str] = []
    try:
        stale = stale_tables(db, tables)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("table_stats.check_failed", error=type(exc).__name__)
        return done
    for t in stale:
        name = t["relname"]
        if name not in AUDIENCE_TABLES:
            continue
        started = time.monotonic()
        try:
            db.execute(text("SET LOCAL lock_timeout = '5s'"))
            db.execute(text("SET LOCAL statement_timeout = '120s'"))
            db.execute(text(f"ANALYZE campaign.{name}"))
            db.commit()
            done.append(name)
            logger.info("table_stats.analyzed", table=name, modified=int(t["n_mod_since_analyze"]),
                        rows=int(t["n_live_tup"]), duration_ms=int((time.monotonic() - started) * 1000))
        except Exception as exc:  # noqa: BLE001 - stale statistics are slower, never wrong
            db.rollback()
            logger.warning("table_stats.analyze_failed", table=name, error=type(exc).__name__)
    return done
