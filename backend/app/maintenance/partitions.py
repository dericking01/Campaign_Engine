"""Idempotent RANGE-partition maintenance for the campaign schema.

Migration 0001 pre-created a fixed window of time partitions (weekly for
events from 2026-01-05, monthly for message_attempts/audit_logs from
2026-01) plus a DEFAULT partition per table. Nothing extended that window,
so events coverage silently ran out on 2026-07-06 and every later event
would have fallen into events_default. This module keeps every RANGE-
partitioned table covered a configurable distance ahead, using exactly the
migration's strategy: same anchors, same period, same naming
(<table>_YYYYMMDD weekly / <table>_YYYYMM monthly), same bounds expressed
as local (Africa/Dar_es_Salaam) midnight.

Safety rules:
- only ever CREATEs partitions in the campaign schema; never detaches,
  drops or moves data;
- a period that would overlap an existing partition is skipped;
- if the DEFAULT partition already holds rows inside a new period, the
  partition is NOT created (Postgres would reject it anyway) and the
  run is reported as failed so an operator can plan the data move;
- one short transaction per partition with conservative lock_timeout /
  statement_timeout, so a busy parent never queues behind us for long.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError

from app.core.logging import get_logger

logger = get_logger(component="partition_maintenance")

SCHEMA = "campaign"
LOCAL_TZ = "Africa/Dar_es_Salaam"
LOCK_TIMEOUT = "3s"
STATEMENT_TIMEOUT = "30s"


@dataclass(frozen=True)
class RangeTable:
    name: str
    column: str
    period: str  # "week" | "month"
    anchor: date
    ahead_days: int  # keep at least this many days covered beyond today
    min_ahead_days: int  # --check fails below this


# Anchors/periods mirror migrations/versions/0001_initial_campaign_schema.py.
TABLES: tuple[RangeTable, ...] = (
    RangeTable("events", "created_at", "week", date(2026, 1, 5), ahead_days=210, min_ahead_days=180),
    RangeTable("message_attempts", "attempted_at", "month", date(2026, 1, 1), ahead_days=210, min_ahead_days=180),
    RangeTable("audit_logs", "created_at", "month", date(2026, 1, 1), ahead_days=210, min_ahead_days=180),
)


def _next_month(d: date) -> date:
    return date(d.year + (d.month == 12), 1 if d.month == 12 else d.month + 1, 1)


def expected_ranges(table: RangeTable, until: date) -> list[tuple[str, date, date]]:
    out: list[tuple[str, date, date]] = []
    cur = table.anchor
    while cur < until:
        if table.period == "week":
            nxt = cur + timedelta(days=7)
            label = cur.strftime("%Y%m%d")
        else:
            nxt = _next_month(cur)
            label = cur.strftime("%Y%m")
        out.append((f"{table.name}_{label}", cur, nxt))
        cur = nxt
    return out


@dataclass
class TableReport:
    table: str
    created: list[str] = field(default_factory=list)
    skipped_overlap: list[str] = field(default_factory=list)
    blocked_default_rows: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    covered_until: str | None = None
    default_rows: int | None = None


def _set_local(conn: Connection) -> None:
    conn.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
    conn.execute(text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
    conn.execute(text(f"SET LOCAL TIME ZONE '{LOCAL_TZ}'"))


def _existing(conn: Connection, table: str) -> list[tuple[str, datetime | None, datetime | None]]:
    """(partition name, lower, upper) for every non-default partition."""
    rows = conn.execute(
        text("""
            SELECT c.relname, pg_get_expr(c.relpartbound, c.oid) AS bound
            FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
            WHERE i.inhparent = to_regclass(:parent)
        """),
        {"parent": f"{SCHEMA}.{table}"},
    ).all()
    out = []
    for name, bound in rows:
        if bound == "DEFAULT":
            continue
        lo, hi = conn.execute(
            text("SELECT split_part(:b, '''', 2)::timestamptz, split_part(:b, '''', 4)::timestamptz"),
            {"b": bound},
        ).one()
        out.append((name, lo, hi))
    return out


def covered_until(conn: Connection, table: str) -> datetime | None:
    """End of the contiguous coverage that contains now()."""
    parts = sorted(_existing(conn, table), key=lambda p: p[1])
    now = conn.execute(text("SELECT now()")).scalar_one()
    end = None
    for _name, lo, hi in parts:
        if end is None:
            if lo <= now < hi:
                end = hi
        elif lo == end:
            end = hi
        elif lo > end:
            break
    return end


def maintain(engine: Engine, today: date | None = None, dry_run: bool = False) -> list[TableReport]:
    today = today or date.today()
    reports = []
    for t in TABLES:
        rep = TableReport(table=t.name)
        reports.append(rep)
        try:
            with engine.begin() as conn:
                _set_local(conn)
                existing = _existing(conn, t.name)
                names = {n for n, _, _ in existing}
            for name, start, end in expected_ranges(t, today + timedelta(days=t.ahead_days)):
                if name in names:
                    continue
                try:
                    with engine.begin() as conn:
                        _set_local(conn)
                        lo, hi = conn.execute(
                            text("SELECT CAST(:s AS timestamptz), CAST(:e AS timestamptz)"),
                            {"s": start.isoformat(), "e": end.isoformat()},
                        ).one()
                        if any(elo < hi and lo < ehi for _, elo, ehi in existing):
                            rep.skipped_overlap.append(name)
                            continue
                        in_default = conn.execute(
                            text(
                                f"SELECT count(*) FROM {SCHEMA}.{t.name}_default "
                                f"WHERE {t.column} >= :lo AND {t.column} < :hi"
                            ),
                            {"lo": lo, "hi": hi},
                        ).scalar_one()
                        if in_default:
                            rep.blocked_default_rows.append(f"{name} ({in_default} rows in default)")
                            continue
                        if dry_run:
                            rep.created.append(f"{name} (dry-run)")
                            continue
                        conn.execute(
                            text(
                                f"CREATE TABLE IF NOT EXISTS {SCHEMA}.{name} PARTITION OF {SCHEMA}.{t.name} "
                                f"FOR VALUES FROM ('{start.isoformat()}') TO ('{end.isoformat()}')"
                            )
                        )
                        rep.created.append(name)
                        existing.append((name, lo, hi))
                except DBAPIError as exc:  # lock timeout etc.: retried next cycle
                    rep.errors.append(f"{name}: {type(exc.orig).__name__}: {str(exc.orig).splitlines()[0]}")
            with engine.begin() as conn:
                _set_local(conn)
                cu = covered_until(conn, t.name)
                rep.covered_until = cu.isoformat() if cu else None
                rep.default_rows = conn.execute(
                    text(f"SELECT count(*) FROM {SCHEMA}.{t.name}_default")
                ).scalar_one()
        except Exception as exc:
            rep.errors.append(f"{type(exc).__name__}: {exc}")
    return reports


def is_healthy(reports: list[TableReport], engine: Engine) -> tuple[bool, list[str]]:
    problems = []
    with engine.connect() as conn:
        now = conn.execute(text("SELECT now()")).scalar_one()
    by_name = {t.name: t for t in TABLES}
    for r in reports:
        t = by_name[r.table]
        if r.errors:
            problems.append(f"{r.table}: errors {r.errors}")
        if r.blocked_default_rows:
            problems.append(f"{r.table}: default partition conflicts {r.blocked_default_rows}")
        if r.default_rows:
            problems.append(f"{r.table}: {r.default_rows} rows in DEFAULT partition")
        if r.covered_until is None:
            problems.append(f"{r.table}: now() not covered by any partition")
        elif datetime.fromisoformat(r.covered_until) - now < timedelta(days=t.min_ahead_days):
            problems.append(f"{r.table}: covered only until {r.covered_until}")
    return (not problems, problems)


def check_only(engine: Engine) -> tuple[bool, list[str]]:
    reports = []
    for t in TABLES:
        rep = TableReport(table=t.name)
        with engine.begin() as conn:
            _set_local(conn)
            cu = covered_until(conn, t.name)
            rep.covered_until = cu.isoformat() if cu else None
            rep.default_rows = conn.execute(text(f"SELECT count(*) FROM {SCHEMA}.{t.name}_default")).scalar_one()
        reports.append(rep)
    return is_healthy(reports, engine)


def run_and_log(engine: Engine, redis_client=None) -> bool:
    """One maintenance cycle; logs the outcome and records status in Redis
    (key maintenance:partitions) so a failure is visible without reading logs."""
    started = time.time()
    reports = maintain(engine)
    ok, problems = is_healthy(reports, engine)
    summary = {
        r.table: {"created": len(r.created), "covered_until": r.covered_until, "default_rows": r.default_rows}
        for r in reports
    }
    if ok:
        logger.info("partitions.maintenance_ok", summary=summary, seconds=round(time.time() - started, 2))
    else:
        logger.error("partitions.maintenance_failed", problems=problems, summary=summary)
    if redis_client is not None:
        try:
            import json

            redis_client.set(
                "maintenance:partitions",
                json.dumps({"ok": ok, "at": int(time.time()), "problems": problems, "summary": summary}),
            )
        except Exception:
            logger.exception("partitions.status_write_failed")
    return ok
