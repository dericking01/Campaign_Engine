"""Customers a base's other campaigns will take before they hold anyone.

A campaign reserves its customers (rotation_members RESERVED) only when its
audience is generated, at window start - prepare_minutes_before. Until
then a scheduled campaign holds nobody, so a new campaign on the same base
would look as if it could reach the same people. This works out, for the
eligibility estimate, which of those people the other campaigns are
expected to take:

* campaigns with an ACTIVE schedule and no run yet for their next date
  (upcoming_runs: WAITING, PREPARING, NEEDS_APPROVAL, DEFERRED), for that
  next run only;
* runs still PENDING or AUDIENCE_GENERATING, for the zones they have not
  filled yet.

Each one's pick is simulated exactly as the audience job selects: the first
``quota`` customers of the zone in MSISDN order that pass *its own* rules
(products, cooldown category, subscriber policy, segment), never anyone an
earlier claim already took. Claims run in the order they will prepare
(preparing runs first, then by prepare time). Read-only.
"""
from __future__ import annotations

import re

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.campaigns import Campaign, CampaignZoneAllocation
from app.rotation.engine import _classified_sql
from app.services.eligibility_service import DEFAULT_COOLDOWN_CATEGORY

MAX_CLAIMS = 10
UPCOMING_STATES = ("WAITING", "PREPARING", "NEEDS_APPROVAL", "DEFERRED")
_PARAM = re.compile(r":(excluded|category|segment)\b")


def _quotas(db: Session, campaign: Campaign, schedule_id: int | None) -> dict[tuple[str, int], int]:
    from app.services.campaign_service import _resolve_zone_quotas, scale_quotas

    allocs = db.query(CampaignZoneAllocation).filter(CampaignZoneAllocation.campaign_id == campaign.id).all()
    try:
        quotas = _resolve_zone_quotas(campaign, allocs)
    except ValueError:
        return {}
    if schedule_id is not None:
        override = db.execute(text("SELECT daily_target FROM campaign.schedules WHERE id = :s"),
                              {"s": schedule_id}).scalar()
        if override:
            quotas = scale_quotas(quotas, int(override))
    return quotas


def pending_claims(db: Session, base_id: int, exclude_campaign_id: int | None = None) -> list[dict]:
    """Claims on ``base_id``, in the order they will take customers. Each:
    campaign id/name, date, state, approval status, its rules and its
    remaining quota per zone of this base."""
    from app.services import upcoming_runs

    sources: list[dict] = []
    for r in db.execute(text("""
        SELECT r.id, r.campaign_id, r.run_date, r.status, r.schedule_id FROM campaign.campaign_runs r
        JOIN campaign.campaigns c ON c.id = r.campaign_id
        WHERE r.status IN ('PENDING', 'AUDIENCE_GENERATING') AND c.archived_at IS NULL ORDER BY r.id
    """)).mappings():
        sources.append({"campaign_id": r["campaign_id"], "run_id": r["id"], "date": r["run_date"].isoformat(),
                        "state": "PREPARING_NOW", "schedule_id": r["schedule_id"]})
    for u in upcoming_runs.upcoming(db)["upcoming"]:
        if u["state"] in UPCOMING_STATES:
            sources.append({"campaign_id": u["campaign_id"], "run_id": None, "date": u["date"],
                            "state": u["state"], "schedule_id": u["schedule_id"]})

    out: list[dict] = []
    seen: set[int] = set()
    for s in sources:
        cid = s["campaign_id"]
        if cid == exclude_campaign_id or cid in seen:
            continue
        seen.add(cid)
        campaign = db.get(Campaign, cid)
        if campaign is None:
            continue
        quotas = {z: q for (z, b), q in _quotas(db, campaign, s["schedule_id"]).items() if b == base_id and q > 0}
        if s["run_id"] is not None and quotas:
            done = dict(db.execute(text("""
                SELECT zone, count(*) FROM campaign.audience_members
                WHERE campaign_run_id = :r AND base_id = :b GROUP BY zone"""),
                {"r": s["run_id"], "b": base_id}).all())
            quotas = {z: q - int(done.get(z, 0)) for z, q in quotas.items() if q - int(done.get(z, 0)) > 0}
        if not quotas:
            continue
        out.append({
            "campaign_id": cid, "campaign_name": campaign.name, "date": s["date"], "state": s["state"],
            "run_id": s["run_id"], "approval_status": campaign.approval_status,
            "excluded": sorted(set(campaign.product_exclusion_codes or [])),
            "category": campaign.cooldown_category or DEFAULT_COOLDOWN_CATEGORY,
            "policy": campaign.subscriber_policy or "EXCLUDE_SUBSCRIBED",
            "segment": campaign.lifecycle_segment, "quotas": quotas,
        })
        if len(out) >= MAX_CLAIMS:
            break
    return out


def fingerprint(claims: list[dict]) -> list:
    return [[c["campaign_id"], c["date"], c["state"], c["excluded"], c["category"], c["policy"], c["segment"],
             sorted(c["quotas"].items())] for c in claims]


def held_sql(n: int, own_policy: str, own_segment: str | None, policies: list[tuple[str, str | None]]) -> str:
    """One statement: claim k's pick (``p{k}``, chained so each skips the
    earlier ones) and, per claim, how many of *this* campaign's available
    customers it takes (``h{k}``)."""
    ctes = []
    for k, (policy, segment) in enumerate(policies):
        cls = _PARAM.sub(lambda m: f":{m.group(1)}_{k}", _classified_sql(policy, segment))
        skip = "".join(f" AND NOT EXISTS (SELECT 1 FROM p{j} WHERE p{j}.customer_msisdn = x.customer_msisdn)"
                       for j in range(k))
        ctes.append(f"p{k} AS MATERIALIZED (SELECT x.customer_msisdn FROM (\n{cls}\n) x WHERE x.c = 0{skip} "
                    f"ORDER BY x.customer_msisdn LIMIT :quota_{k})")
    # This campaign's own rules, checked only on the customers the claims
    # pick (not on the whole zone again).
    picked = " UNION ALL ".join(f"SELECT customer_msisdn FROM p{k}" for k in range(n))
    own_cls = _classified_sql(own_policy, own_segment) + f" AND bm.customer_msisdn IN ({picked})"
    ctes.append(f"own AS MATERIALIZED (SELECT x.customer_msisdn FROM (\n{own_cls}\n) x WHERE x.c = 0)")
    cols = ", ".join(f"(SELECT count(*) FROM own JOIN p{k} USING (customer_msisdn)) AS h{k}" for k in range(n))
    return "WITH " + ",\n".join(ctes) + f"\nSELECT {cols}"


def zone_held(db: Session, *, base_id: int, base_version_id: int, zone: str, cycle: int, excluded: list[str],
              category: str, policy: str, segment: str | None, claims: list[dict]) -> list[int]:
    """Per claim (that has a quota in ``zone``), how many of this campaign's
    available customers in the zone it is expected to take."""
    if not claims:
        return []
    params: dict = {"base_id": base_id, "bv": base_version_id, "zone": zone, "cycle": cycle,
                    "excluded": excluded, "category": category}
    if segment:
        params["segment"] = segment
    for k, c in enumerate(claims):
        params.update({f"excluded_{k}": c["excluded"], f"category_{k}": c["category"],
                       f"quota_{k}": int(c["quotas"][zone])})
        if c["segment"]:
            params[f"segment_{k}"] = c["segment"]
    sql = held_sql(len(claims), policy, segment, [(c["policy"], c["segment"]) for c in claims])
    row = db.execute(text(sql), params).one()
    return [int(v) for v in row]


def approximate_held(available: int, claims: list[dict], zone: str) -> list[int]:
    """Fallback when the exact count cannot finish in time: each claim takes
    its quota from what is left (an upper bound: it ignores rule
    differences between the campaigns)."""
    out, left = [], available
    for c in claims:
        n = min(left, int(c["quotas"][zone]))
        out.append(n)
        left -= n
    return out
