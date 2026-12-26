"""One operational snapshot for GET /system/metrics (Phase 2 §14).

Everything here is cheap and bounded: Redis reads of the counters, gauges,
rate series and heartbeats the workers already publish, plus a few indexed
or tiny queries (projection freshness, outbox age, active-run progress -
the latter cached briefly because a 2.5M-message run's status breakdown is
an index scan, not something to repeat on every dashboard poll).
"""

from __future__ import annotations

import json
import threading
import time

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.observability import metrics
from app.redis.client import get_redis

CHANNELS = ("SMS", "IVR", "DOCTOR")
HEARTBEAT_STALE_S = 45
_RUN_CACHE_S = 10
_run_cache: dict[int, tuple[float, dict]] = {}
_run_cache_lock = threading.Lock()


def _tps(series: list[int]) -> dict:
    last10 = series[-10:]
    return {
        "last_1s": series[-1] if series else 0,
        "avg_10s": round(sum(last10) / max(1, len(last10)), 2),
        "avg_60s": round(sum(series) / max(1, len(series)), 2),
        "max_1s_60s": max(series) if series else 0,
    }


def _factor() -> float:
    from app.redis.ratelimit import effective_factor
    return effective_factor()


def throughput(db: Session) -> dict:
    limits = {
        r.channel: r.tps_allocation
        for r in db.execute(
            text("SELECT channel, tps_allocation FROM campaign.channel_configs")
        ).all()
    }
    now = int(time.time())
    out, total = {}, [0] * 60
    for ch in CHANNELS:
        sent = metrics.rate_series(f"dispatch:{ch}:status:SENT", 60, now=now)
        req = metrics.rate_series(f"dispatch:{ch}:gateway_requests", 60, now=now)
        total = [a + b for a, b in zip(total, req, strict=True)]
        out[ch] = {
            "limit_tps": limits.get(ch),
            "effective_limit_tps": round(float(limits[ch]) * _factor(), 2) if limits.get(ch) else None,
            "gateway_requests": _tps(req),
            "accepted": _tps(sent),
            "series_60s": req,
        }
    g = get_settings().global_tps_limit
    out["GLOBAL"] = {"limit_tps": g, "effective_limit_tps": round(g * _factor(), 2),
                     "gateway_requests": _tps(total)}
    return out


def workers() -> list[dict]:
    r = get_redis()
    keys = list(r.scan_iter("worker:heartbeat:*", count=500))
    vals = r.mget(keys) if keys else []
    now = time.time()
    rows = []
    for k, v in zip(keys, vals, strict=True):
        parts = k.decode().split(":", 3)
        wtype = parts[2] if len(parts) > 2 else "?"
        host = parts[3] if len(parts) > 3 else None
        try:
            data = json.loads(v) if v and v.startswith(b"{") else {"ts": int(v or 0)}
        except ValueError:
            data = {}
        age = round(now - float(data.get("ts", 0)), 1)
        rows.append(
            {
                "worker_type": wtype,
                "host": host,
                "age_s": age,
                "healthy": age <= HEARTBEAT_STALE_S,
                **{k2: v2 for k2, v2 in data.items() if k2 not in ("ts", "pid")},
            }
        )
    return sorted(rows, key=lambda x: (x["worker_type"], x["host"] or ""))


def projection(db: Session) -> list[dict]:
    max_age_h = get_settings().subscription_projection_max_age_hours
    rows = (
        db.execute(
            text("""
        SELECT product_code, last_success_at, last_attempt_at, last_error,
               EXTRACT(EPOCH FROM now() - last_success_at) / 3600 AS age_h
        FROM campaign.subscription_sync_status ORDER BY product_code
    """)
        )
        .mappings()
        .all()
    )
    return [
        {
            "product_code": r["product_code"],
            "last_success_at": r["last_success_at"].isoformat() if r["last_success_at"] else None,
            "age_hours": round(float(r["age_h"]), 2) if r["age_h"] is not None else None,
            "fresh": r["age_h"] is not None and float(r["age_h"]) <= max_age_h,
            "last_error": r["last_error"],
        }
        for r in rows
    ]


def outbox(db: Session) -> dict:
    row = db.execute(
        text("""
        SELECT count(*) AS n, EXTRACT(EPOCH FROM now() - min(created_at)) AS oldest_s
        FROM campaign.events WHERE published_at IS NULL
    """)
    ).one()
    return {"unpublished": row.n, "oldest_unpublished_age_s": round(float(row.oldest_s or 0), 1)}


def active_runs(db: Session) -> list[dict]:
    runs = (
        db.execute(
            text("""
        SELECT id, campaign_id, status, status_reason, started_at
        FROM campaign.campaign_runs WHERE status IN ('RUNNING', 'PAUSED') ORDER BY id LIMIT 20
    """)
        )
        .mappings()
        .all()
    )
    out = []
    for r in runs:
        with _run_cache_lock:
            hit = _run_cache.get(r["id"])
        if hit and time.time() - hit[0] < _RUN_CACHE_S:
            counts = hit[1]
        else:
            counts = {
                s: n
                for s, n in db.execute(
                    text(
                        "SELECT status, count(*) FROM campaign.messages"
                        " WHERE campaign_run_id = :id GROUP BY status"
                    ),
                    {"id": r["id"]},
                ).all()
            }
            with _run_cache_lock:
                _run_cache[r["id"]] = (time.time(), counts)
        total = sum(counts.values())
        done = sum(
            n
            for s, n in counts.items()
            if s in ("SENT", "DEAD", "FAILED_UNCONFIRMED", "CANCELLED", "SUPPRESSED", "FAILED")
        )
        out.append(
            {
                "run_id": r["id"],
                "campaign_id": r["campaign_id"],
                "status": r["status"],
                "status_reason": r["status_reason"],
                "messages_total": total,
                "messages_terminal": done,
                "progress_pct": round(100 * done / total, 2) if total else 0.0,
                "by_status": counts,
            }
        )
    return out


def snapshot(db: Session) -> dict:
    snap: dict = {"generated_at": int(time.time())}
    try:
        snap["throughput"] = throughput(db)
        snap["workers"] = workers()
        m = metrics.read_all()
        snap["counters"] = m["counters"]
        snap["gauges"] = m["gauges"]
        snap["redis"] = "ok"
    except Exception as exc:  # noqa: BLE001 - Redis down must still show DB-side state
        snap["redis"] = f"unavailable: {type(exc).__name__}"
    snap["projection_freshness"] = projection(db)
    snap["outbox"] = outbox(db)
    snap["active_runs"] = active_runs(db)
    db.rollback()
    return snap
