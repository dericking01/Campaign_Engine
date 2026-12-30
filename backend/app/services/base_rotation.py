"""How far each base has been rotated, for choosing the next base to target.

Rotation works per base and zone (app.rotation.engine): a cycle lasts until
the zone's fresh eligible customers run out, then the next cycle starts and
everyone becomes selectable again. So:

* completed rotations = cycles finished = current cycle number - 1;
* current-cycle progress = customers used in the current cycle (contacted,
  ambiguous or permanently failed) out of those eligible when the cycle
  started (rotation_state.total_eligible_at_cycle_start), or out of all
  members when that is unknown;
* rotations = completed + current progress, e.g. 1.25.

Customers who are never eligible (DND, subscribed, ...) are never used, so
a rotation completes before every member has been contacted; the share of
members used is reported too. Read-only; cached for a minute.
"""
from __future__ import annotations

import json
import time
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.redis.client import get_redis
from app.services import audience_estimate

logger = get_logger()

CACHE_KEY = "campaign:base_rotation"
CACHE_TTL_SECONDS = 60
USED = ("CONTACTED", "AMBIGUOUS", "FAILED")
NEARLY_EXHAUSTED = 0.9


def _iso(v: datetime | None) -> str | None:
    return v.isoformat() if v else None


def summary(db: Session, *, use_cache: bool = True) -> dict:
    if use_cache:
        try:
            raw = get_redis().get(CACHE_KEY)
            if raw:
                return {**json.loads(raw), "cached": True}
        except Exception as exc:  # noqa: BLE001
            logger.warning("base_rotation.cache_read_failed", error=type(exc).__name__)

    bases = db.execute(text("""
        SELECT b.id, b.name, b.is_active, v.id AS version_id, v.member_count, v.committed_at
        FROM campaign.bases b LEFT JOIN campaign.base_versions v ON v.base_id = b.id AND v.is_current
        ORDER BY b.id
    """)).mappings().all()
    states = {(r.base_id, r.zone): r for r in db.execute(text("""
        SELECT base_id, zone, cycle_number, cycle_started_at, total_eligible_at_cycle_start FROM campaign.rotation_state
    """)).all()}
    usage: dict[tuple, dict] = {}
    for r in db.execute(text("""
        SELECT base_id, zone, cycle_number, state, count(*) AS n, max(updated_at) AS last_at,
               count(DISTINCT campaign_run_id) AS runs
        FROM campaign.rotation_members GROUP BY 1, 2, 3, 4
    """)).all():
        usage.setdefault((r.base_id, r.zone), []).append(r)
    run_counts = dict(db.execute(text("""
        SELECT base_id, count(DISTINCT campaign_run_id) FROM campaign.rotation_members
        WHERE state <> 'RELEASED' GROUP BY 1
    """)).all())

    out = []
    for b in bases:
        zones_out = []
        if b.version_id is not None:
            try:
                zones = audience_estimate.base_zones(db, b.id)["zones"]
            except audience_estimate.NoCurrentVersion:
                zones = []
            for z in zones:
                key = (b.id, z["zone"])
                st = states.get(key)
                cycle = int(st.cycle_number) if st else 1
                rows = usage.get(key, [])
                used = sum(r.n for r in rows if r.cycle_number == cycle and r.state in USED)
                reserved = sum(r.n for r in rows if r.state == "RESERVED")
                ever = sum(r.n for r in rows if r.state in ("CONTACTED", "AMBIGUOUS"))
                last = max((r.last_at for r in rows if r.state != "RELEASED"), default=None)
                eligible_start = int(st.total_eligible_at_cycle_start) if st and st.total_eligible_at_cycle_start else None
                denom = eligible_start or z["members"]
                progress = min(1.0, used / denom) if denom else 0.0
                # Fully used: the rotation is complete even before the next run opens a new one.
                completed = cycle if progress >= 1.0 else cycle - 1
                progress = 0.0 if progress >= 1.0 else progress
                zones_out.append({
                    "zone": z["zone"], "members": z["members"], "cycle_number": cycle,
                    "completed_rotations": completed, "cycle_started_at": _iso(st.cycle_started_at) if st else None,
                    "eligible_at_cycle_start": eligible_start, "used_this_cycle": used,
                    "reserved_now": reserved, "contacted_customers": ever,
                    "cycle_progress": round(progress, 4),
                    "members_used_share": round(used / z["members"], 4) if z["members"] else 0.0,
                    "rotations": round(completed + progress, 2), "last_used_at": _iso(last),
                })
        members = sum(z["members"] for z in zones_out)
        used = sum(z["used_this_cycle"] for z in zones_out)
        # A multi-zone base: zone rotations averaged by members (single-zone
        # bases, all of today's, are simply their zone).
        rotations = round(sum(z["rotations"] * z["members"] for z in zones_out) / members, 2) if members else 0.0
        completed = min((z["completed_rotations"] for z in zones_out), default=0)
        progress = round(sum(z["cycle_progress"] * z["members"] for z in zones_out) / members, 4) if members else 0.0
        last_used = max((z["last_used_at"] for z in zones_out if z["last_used_at"]), default=None)
        reserved = sum(z["reserved_now"] for z in zones_out)
        if not zones_out:
            status = "NO_MEMBERS"
        elif reserved:
            status = "IN_USE"
        elif rotations == 0:
            status = "FRESH"
        elif progress >= NEARLY_EXHAUSTED:
            status = "NEARLY_EXHAUSTED"
        elif progress == 0:
            status = "ROTATION_COMPLETE"
        else:
            status = "PARTIAL"
        out.append({
            "base_id": b.id, "name": b.name, "is_active": b.is_active, "base_version_id": b.version_id,
            "members": members or (b.member_count or 0), "zones": zones_out,
            "rotations": rotations, "completed_rotations": completed, "cycle_progress": progress,
            "used_this_cycle": used, "members_used_share": round(used / members, 4) if members else 0.0,
            "contacted_customers": sum(z["contacted_customers"] for z in zones_out),
            "reserved_now": reserved, "runs": int(run_counts.get(b.id, 0)), "last_used_at": last_used,
            "status": status, "suggested_next": False,
        })

    # Suggest the least-rotated active base, then the longest unused; a base
    # in use by a run is skipped. Eligibility (cooldown, DND...) is not part of
    # this; the campaign form's eligibility check covers it.
    candidates = [b for b in out if b["is_active"] and b["status"] not in ("NO_MEMBERS", "IN_USE")]
    if candidates:
        best = min(candidates, key=lambda b: (b["rotations"], b["last_used_at"] or "", -b["members"]))
        best["suggested_next"] = True
    result = {"bases": out, "computed_at": time.time()}
    try:
        get_redis().set(CACHE_KEY, json.dumps(result), ex=CACHE_TTL_SECONDS)
    except Exception as exc:  # noqa: BLE001
        logger.warning("base_rotation.cache_write_failed", error=type(exc).__name__)
    return {**result, "cached": False}


DETAIL_KEY = "campaign:base_rotation_detail:{}:{}"
DETAIL_TTL_SECONDS = 600


def detail(db: Session, base_id: int, category: str = "GENERAL") -> dict:
    """Contact history that rotation alone cannot show, because rotation is
    counted per base while bases can share customers: how many of this base's
    members were contacted through any base's rotation (and through other
    bases only), and how many are in cooldown now. Read-only, about 5 to 15 seconds on a large base; cached."""
    version_id, _ = audience_estimate.current_version(db, base_id)
    key = DETAIL_KEY.format(version_id, category)
    try:
        raw = get_redis().get(key)
        if raw:
            return {**json.loads(raw), "cached": True}
    except Exception as exc:  # noqa: BLE001
        logger.warning("base_rotation.cache_read_failed", error=type(exc).__name__)
    started = time.monotonic()
    audience_estimate._read_only(db)  # noqa: SLF001 - same read-only, time-limited transaction
    try:
        row = db.execute(text("""
            SELECT count(*) AS members,
                   count(*) FILTER (WHERE rc.m IS NOT NULL) AS contacted_any_base,
                   count(*) FILTER (WHERE rc.m IS NOT NULL AND rc.only_other) AS contacted_via_other_bases,
                   count(*) FILTER (WHERE cd.m IS NOT NULL) AS in_cooldown,
                   count(*) FILTER (WHERE cd.until < now() + interval '7 days') AS cooldown_ending_7d,
                   count(*) FILTER (WHERE rc.m IS NULL AND cd.m IS NULL) AS untouched,
                   max(cd.until) AS cooldown_clears_by
            FROM campaign.base_members bm
            LEFT JOIN (SELECT customer_msisdn AS m, bool_and(base_id <> :b) AS only_other
                       FROM campaign.rotation_members WHERE state IN ('CONTACTED', 'AMBIGUOUS')
                       GROUP BY 1) rc ON rc.m = bm.customer_msisdn
            LEFT JOIN (SELECT customer_msisdn AS m, max(cooldown_until) AS until FROM campaign.cooldown_state
                       WHERE campaign_category = :cat AND cooldown_until > now() GROUP BY 1) cd
                   ON cd.m = bm.customer_msisdn
            WHERE bm.base_version_id = :v
        """), {"b": base_id, "v": version_id, "cat": category}).one()
    finally:
        db.rollback()
    out = {
        "base_id": base_id, "base_version_id": version_id, "cooldown_category": category,
        "members": int(row.members), "contacted_any_base": int(row.contacted_any_base),
        "contacted_via_other_bases": int(row.contacted_via_other_bases),
        "in_cooldown": int(row.in_cooldown), "cooldown_ending_7d": int(row.cooldown_ending_7d),
        "cooldown_clears_by": _iso(row.cooldown_clears_by), "untouched": int(row.untouched),
        "computed_at": time.time(),
        "duration_ms": int((time.monotonic() - started) * 1000),
    }
    try:
        get_redis().set(key, json.dumps(out), ex=DETAIL_TTL_SECONDS)
    except Exception as exc:  # noqa: BLE001
        logger.warning("base_rotation.cache_write_failed", error=type(exc).__name__)
    return {**out, "cached": False}


# Cooldown per base, for the bases table. One query covers every base (about
# 7 s in production), so it is served from Redis and refreshed in the
# background: a fresh copy for COOLDOWN_FRESH_SECONDS, a stale copy that is
# still shown (and triggers a refresh) for a day.
COOLDOWN_KEY = "campaign:base_cooldown"
COOLDOWN_LOCK = "campaign:base_cooldown:refreshing"
COOLDOWN_FRESH_SECONDS = 300
COOLDOWN_STALE_SECONDS = 86400


def _compute_cooldowns(db: Session) -> dict:
    started = time.monotonic()
    audience_estimate._read_only(db)  # noqa: SLF001
    try:
        rows = db.execute(text("""
            WITH cd AS (SELECT customer_msisdn AS m, max(cooldown_until) AS until
                        FROM campaign.cooldown_state WHERE cooldown_until > now() GROUP BY 1)
            SELECT v.base_id, count(*) AS in_cooldown, min(cd.until) AS first_clears, max(cd.until) AS all_clear,
                   count(*) FILTER (WHERE cd.until < now() + interval '1 day') AS clears_24h
            FROM campaign.base_versions v
            JOIN campaign.base_members bm ON bm.base_version_id = v.id
            JOIN cd ON cd.m = bm.customer_msisdn
            WHERE v.is_current GROUP BY 1
        """)).all()
    finally:
        db.rollback()
    return {
        "bases": {str(r.base_id): {
            "in_cooldown": int(r.in_cooldown), "clears_within_24h": int(r.clears_24h),
            "first_clears_at": _iso(r.first_clears), "all_clear_at": _iso(r.all_clear),
        } for r in rows},
        "computed_at": time.time(),
        "duration_ms": int((time.monotonic() - started) * 1000),
    }


def refresh_cooldowns() -> dict | None:
    """Recompute and cache; only one refresh runs at a time."""
    from app.core.db import SessionLocal

    r = get_redis()
    if not r.set(COOLDOWN_LOCK, "1", nx=True, ex=180):
        return None
    try:
        with SessionLocal() as db:
            out = _compute_cooldowns(db)
        r.set(COOLDOWN_KEY, json.dumps(out), ex=COOLDOWN_STALE_SECONDS)
        return out
    except Exception as exc:  # noqa: BLE001
        logger.warning("base_cooldown.refresh_failed", error=type(exc).__name__)
        return None
    finally:
        r.delete(COOLDOWN_LOCK)


def cooldowns(*, fresh: bool = False) -> dict:
    """Per base (current version): members in an active cooldown (any
    category), when the first and the last of them clear, and how many clear
    within 24 hours. Bases with nobody in cooldown are absent."""
    import threading

    cached = None
    try:
        raw = get_redis().get(COOLDOWN_KEY)
        cached = json.loads(raw) if raw else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("base_cooldown.cache_read_failed", error=type(exc).__name__)
    if cached and not fresh:
        stale = time.time() - cached["computed_at"] > COOLDOWN_FRESH_SECONDS
        if stale:
            threading.Thread(target=refresh_cooldowns, daemon=True).start()
        return {**cached, "cached": True, "stale": stale}
    out = refresh_cooldowns()
    if out is None:  # another refresh is running, or it failed
        if cached:
            return {**cached, "cached": True, "stale": True}
        return {"bases": {}, "computed_at": None, "cached": False, "stale": True, "pending": True}
    return {**out, "cached": False, "stale": False}
