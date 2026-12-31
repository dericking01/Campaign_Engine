"""What the campaign form needs before a campaign exists: which zones a base
covers, and how many of each zone's customers a run could select right now.

The estimate reuses the rotation engine's own breakdown
(``rotation.engine.zone_breakdown``): the same classification the audience
job runs before it selects, so the form and the job cannot disagree. It runs
in a read-only transaction with a statement timeout and never touches the
rotation state (the job's ``_current_cycle`` inserts a row; this only reads
it). Results are cached briefly in Redis because a 3.6M-member zone takes
about ten seconds to classify.
"""
from __future__ import annotations

import hashlib
import json
import time

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.redis.client import get_redis
from app.rotation.engine import zone_breakdown
from app.services import upcoming_claims
from app.services.eligibility_service import DEFAULT_COOLDOWN_CATEGORY

logger = get_logger()

ZONES_KEY = "campaign:base_zones:{}"  # a base version's members never change
ZONES_TTL_SECONDS = 7 * 86400
ESTIMATE_KEY = "campaign:audience_estimate:{}"
ESTIMATE_TTL_SECONDS = 300
STATEMENT_TIMEOUT = "120s"


class NoCurrentVersion(LookupError):
    pass


def current_version(db: Session, base_id: int) -> tuple[int, int | None]:
    row = db.execute(
        text("SELECT id, member_count FROM campaign.base_versions WHERE base_id = :b AND is_current"),
        {"b": base_id},
    ).first()
    if row is None:
        raise NoCurrentVersion(f"base {base_id} has no current version")
    return int(row.id), row.member_count


def _cache_get(key: str) -> dict | None:
    try:
        raw = get_redis().get(key)
        return json.loads(raw) if raw else None
    except Exception as exc:  # noqa: BLE001 - the cache is an optimisation
        logger.warning("audience_estimate.cache_read_failed", error=type(exc).__name__)
        return None


def _cache_set(key: str, value: dict, ttl: int) -> None:
    try:
        get_redis().set(key, json.dumps(value), ex=ttl)
    except Exception as exc:  # noqa: BLE001
        logger.warning("audience_estimate.cache_write_failed", error=type(exc).__name__)


def _read_only(db: Session) -> None:
    db.rollback()  # SET TRANSACTION must be the first statement of a transaction
    db.execute(text("SET TRANSACTION READ ONLY"))
    db.execute(text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))


def base_zones(db: Session, base_id: int, *, own_transaction: bool = True) -> dict:
    """Members per zone in the base's current version. Members without a
    zone are reported as ``unzoned_members``: no zone quota can reach them.
    With own_transaction=False it runs inside the caller's transaction
    (no read-only switch, no rollback), for use while saving a campaign."""
    version_id, member_count = current_version(db, base_id)
    key = ZONES_KEY.format(version_id)
    cached = _cache_get(key)
    if cached is not None:
        return cached
    query = text("""
        SELECT territory AS zone, count(*) AS members FROM campaign.base_members
        WHERE base_version_id = :v GROUP BY territory ORDER BY count(*) DESC
    """)
    if own_transaction:
        _read_only(db)
        try:
            rows = db.execute(query, {"v": version_id}).all()
        finally:
            db.rollback()
    else:
        rows = db.execute(query, {"v": version_id}).all()
    out = {
        "base_id": base_id,
        "base_version_id": version_id,
        "member_count": member_count,
        "zones": [{"zone": r.zone, "members": int(r.members)} for r in rows if r.zone is not None],
        "unzoned_members": sum(int(r.members) for r in rows if r.zone is None),
    }
    _cache_set(key, out, ZONES_TTL_SECONDS)
    return out


def estimate(db: Session, *, base_id: int, excluded_product_codes: list[str], cooldown_category: str | None,
             subscriber_policy: str = "EXCLUDE_SUBSCRIBED", lifecycle_segment: str | None = None,
             campaign_id: int | None = None) -> dict:
    """Per zone of the base: who a run would skip now, by first matching
    rule, and how many remain. ``reusable_after_rotation`` is the part of
    rotation_consumed that a new rotation cycle frees (the engine starts one
    within the same run when fresh customers run out); members held by
    another active run stay excluded. ``upcoming_claims`` are customers who
    would be available now but whom other campaigns on this base, scheduled
    or still preparing, are expected to take first (app.services.
    upcoming_claims); ``campaign_id`` (the campaign being edited) is not
    counted against itself."""
    zones = base_zones(db, base_id)
    version_id = zones["base_version_id"]
    category = cooldown_category or DEFAULT_COOLDOWN_CATEGORY
    excluded = sorted(set(excluded_product_codes))
    _read_only(db)
    try:
        claims = upcoming_claims.pending_claims(db, base_id, exclude_campaign_id=campaign_id)
    finally:
        db.rollback()
    params = [base_id, version_id, excluded, category, subscriber_policy, lifecycle_segment,
              upcoming_claims.fingerprint(claims)]
    key = ESTIMATE_KEY.format(hashlib.sha256(json.dumps(params).encode()).hexdigest()[:32])
    cached = _cache_get(key)
    if cached is not None:
        return {**cached, "cached": True}

    started = time.monotonic()
    out_zones = []
    totals: dict[int, int] = {}
    _read_only(db)
    try:
        for z in zones["zones"]:
            zone = z["zone"]
            cycle = db.execute(
                text("SELECT cycle_number FROM campaign.rotation_state WHERE base_id = :b AND zone = :z"),
                {"b": base_id, "z": zone},
            ).scalar() or 1
            row = zone_breakdown(db, base_id=base_id, base_version_id=version_id, zone=zone, cycle=cycle,
                                 excluded=excluded, category=category, policy=subscriber_policy,
                                 segment=lifecycle_segment)
            held = db.execute(
                text("SELECT count(*) FROM campaign.rotation_members "
                     "WHERE base_id = :b AND zone = :z AND state = 'RESERVED'"),
                {"b": base_id, "z": zone},
            ).scalar_one() if row["rotation_consumed"] else 0
            zclaims = [c for c in claims if zone in c["quotas"]] if row["available"] else []
            approximate = False
            try:
                with db.begin_nested():  # a timeout here must not lose the breakdown
                    taken = upcoming_claims.zone_held(
                        db, base_id=base_id, base_version_id=version_id, zone=zone, cycle=cycle, excluded=excluded,
                        category=category, policy=subscriber_policy, segment=lifecycle_segment, claims=zclaims)
            except Exception as exc:  # noqa: BLE001 - statement timeout on a very large zone
                logger.warning("audience_estimate.claims_approximated", base_id=base_id, zone=zone,
                               error=type(exc).__name__)
                taken = upcoming_claims.approximate_held(int(row["available"]), zclaims, zone)
                approximate = True
            for c, n in zip(zclaims, taken):
                totals[c["campaign_id"]] = totals.get(c["campaign_id"], 0) + n
            counts = {k: int(v) for k, v in row.items()}
            counts["upcoming_claims"] = sum(taken)
            counts["available"] -= counts["upcoming_claims"]
            out_zones.append({
                "zone": zone,
                "cycle_number": int(cycle),
                **counts,
                # Upper bound: a held member may also match an earlier rule.
                "reusable_after_rotation": max(0, int(row["rotation_consumed"]) - int(held)),
                "claims": [{"campaign_id": c["campaign_id"], "customers": n} for c, n in zip(zclaims, taken) if n],
                "claims_approximate": approximate,
            })
    finally:
        db.rollback()
    out = {
        "base_id": base_id,
        "base_version_id": version_id,
        "member_count": zones["member_count"],
        "unzoned_members": zones["unzoned_members"],
        "cooldown_category": category,
        "excluded_product_codes": excluded,
        "subscriber_policy": subscriber_policy,
        "zones": out_zones,
        "total_available": sum(z["available"] for z in out_zones),
        "upcoming_campaigns": [
            {k: c[k] for k in ("campaign_id", "campaign_name", "date", "state", "run_id", "approval_status")}
            | {"customers": totals.get(c["campaign_id"], 0)}
            for c in claims if totals.get(c["campaign_id"])
        ],
        "computed_at": time.time(),
        "duration_ms": int((time.monotonic() - started) * 1000),
    }
    _cache_set(key, out, ESTIMATE_TTL_SECONDS)
    logger.info("audience_estimate.computed", base_id=base_id, zones=len(out_zones), duration_ms=out["duration_ms"])
    return {**out, "cached": False}
