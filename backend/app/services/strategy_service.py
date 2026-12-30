"""Campaign strategy: message variants and their deterministic assignment.

Campaign types
- GENERAL / LIFECYCLE: one variant (per channel) for every eligible customer.
- SMART: ordered rules over verified attributes; first match (priority, then
  key) wins; customers matching no rule (incl. unavailable attributes) get
  the mandatory fallback variant.
- AB: stable hash bucket of (campaign, MSISDN) -> optional holdout (no
  message) then variants by weight; the same customer always lands in the
  same arm of the same campaign.
- SERIES: one step per run (campaign_runs.series_step); missed runs never
  accumulate - the next run sends the next step only.

Only attributes that exist in verified AfyaCall data are offered
(ATTRIBUTES). Demographics (gender, age) do not exist in any source and are
listed as unavailable; nothing is inferred. All rule values are bound
parameters - attribute SQL comes only from this registry.
"""

from __future__ import annotations

import json
from collections import defaultdict

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services import template_service as ts

CAMPAIGN_TYPES = ("GENERAL", "SMART", "AB", "LIFECYCLE", "SERIES")
INTENTS = ("ACQUISITION", "ENGAGEMENT", "RETENTION", "REACTIVATION", "PROMOTION", "AWARENESS")
SUBSCRIBER_POLICIES = ("EXCLUDE_SUBSCRIBED", "TARGET_ACTIVE_SUBSCRIBERS")
LIFECYCLE_SEGMENTS = ("NEW", "ACTIVE", "INACTIVE", "FORMER", "RECENTLY_ACTIVATED")
OPS = ("eq", "neq", "in", "not_in", "between", "is_null", "not_null")
HOLDOUT = "HOLDOUT"


class StrategyError(ValueError):
    pass


# key -> (label, type, SQL over the attrs CTE, source, available)
ATTRIBUTES: dict[str, dict] = {
    "zone": {"label": "Zone / territory", "type": "enum", "sql": "a.zone", "source": "customer base file"},
    "subscription_status": {
        "label": "AfyaCall subscription status", "type": "enum", "sql": "a.subscription_status",
        "values": ["ACTIVE", "FORMER", "NONE"], "source": "subscriber projection (subscription.subscribers)"},
    "subscribed_product": {
        "label": "Currently subscribed product", "type": "enum", "sql": "a.subscribed_products",
        "array": True, "source": "subscriber projection"},
    "lifecycle_stage": {
        "label": "Lifecycle stage", "type": "enum", "sql": "a.lifecycle_stage",
        "values": ["NEW", "RECENTLY_ACTIVATED", "ACTIVE", "INACTIVE", "FORMER", "NONE"],
        "source": "lifecycle projection (opt-in, churn and charge history)"},
    "campaign_contacts_7d": {
        "label": "Campaign contacts in the last 7 days", "type": "number", "sql": "a.campaign_contacts_7d",
        "source": "contact frequency ledger"},
    "engaged_30d": {
        "label": "Engaged in the last 30 days (chat or doctor)", "type": "bool", "sql": "a.engaged_30d",
        "source": "engagement projection (chat inbound, doctor usage)"},
}
UNAVAILABLE = {
    "gender": "No gender field exists in any AfyaCall source.",
    "age_band": "No age or date of birth exists in any AfyaCall source.",
}


def _attrs_cte(member_sql: str) -> str:
    """member_sql must yield (customer_msisdn, zone). Lifecycle/engagement
    columns read the analytics projections (empty -> NONE / false)."""
    return f"""
        a AS (
            SELECT mem.customer_msisdn AS msisdn, mem.zone,
                   CASE WHEN EXISTS (SELECT 1 FROM campaign.customer_subscription_state s
                                     WHERE s.customer_msisdn = mem.customer_msisdn AND s.is_subscribed) THEN 'ACTIVE'
                        WHEN EXISTS (SELECT 1 FROM campaign.customer_subscription_state s
                                     WHERE s.customer_msisdn = mem.customer_msisdn) THEN 'FORMER'
                        ELSE 'NONE' END AS subscription_status,
                   ARRAY(SELECT s.product_code FROM campaign.customer_subscription_state s
                         WHERE s.customer_msisdn = mem.customer_msisdn AND s.is_subscribed) AS subscribed_products,
                   COALESCE((SELECT l.stage FROM campaign.customer_lifecycle_stage l
                             WHERE l.customer_msisdn = mem.customer_msisdn
                             ORDER BY array_position(ARRAY['NEW','RECENTLY_ACTIVATED','ACTIVE','INACTIVE',
                                                           'FORMER','NONE'], l.stage) LIMIT 1), 'NONE')
                       AS lifecycle_stage,
                   (SELECT count(*) FROM campaign.contact_frequency cf
                    WHERE cf.customer_msisdn = mem.customer_msisdn AND cf.state IN ('CONTACTED','AMBIGUOUS')
                      AND cf.source <> 'LEGACY_IMPORT' AND cf.contacted_at > now() - interval '7 days')
                       AS campaign_contacts_7d,
                   EXISTS (SELECT 1 FROM campaign.customer_engagement e
                           WHERE e.customer_msisdn = mem.customer_msisdn
                             AND e.last_engaged_at > now() - interval '30 days') AS engaged_30d
            FROM ({member_sql}) mem
        )"""


def _cond_sql(cond: dict, params: dict, n: list[int]) -> str:
    attr = ATTRIBUTES.get(cond.get("attribute"))
    if attr is None:
        raise StrategyError(f"unknown or unavailable attribute {cond.get('attribute')!r}")
    op, col = cond.get("op"), attr["sql"]
    if op not in OPS:
        raise StrategyError(f"unknown operator {op!r}")

    def p(v):
        n[0] += 1
        k = f"rv{n[0]}"
        params[k] = v
        return f":{k}"

    v = cond.get("value")
    if attr.get("array"):
        if op in ("eq", "in"):
            vals = v if isinstance(v, list) else [v]
            return f"({col} && CAST({p([str(x) for x in vals])} AS text[]))"
        if op in ("neq", "not_in"):
            vals = v if isinstance(v, list) else [v]
            return f"(NOT ({col} && CAST({p([str(x) for x in vals])} AS text[])))"
        if op == "is_null":
            return f"(cardinality({col}) = 0)"
        if op == "not_null":
            return f"(cardinality({col}) > 0)"
        raise StrategyError(f"operator {op} not supported for {cond['attribute']}")
    if op == "is_null":
        return f"({col} IS NULL OR CAST({col} AS text) = 'NONE')"
    if op == "not_null":
        return f"({col} IS NOT NULL AND CAST({col} AS text) <> 'NONE')"
    if attr["type"] == "number":
        if op == "between":
            if not (isinstance(v, list) and len(v) == 2):
                raise StrategyError("between needs [min, max]")
            return f"({col} BETWEEN {p(float(v[0]))} AND {p(float(v[1]))})"
        if op in ("in", "not_in"):
            raise StrategyError("use between for numeric attributes")
        return f"({col} {'=' if op == 'eq' else '<>'} {p(float(v))})"
    if attr["type"] == "bool":
        if op not in ("eq", "neq"):
            raise StrategyError("boolean attributes support eq / neq")
        return f"({col} {'=' if op == 'eq' else '<>'} {p(bool(v))})"
    if op in ("in", "not_in"):
        vals = [str(x) for x in (v if isinstance(v, list) else [v])]
        return f"({'NOT ' if op == 'not_in' else ''}({col} = ANY(CAST({p(vals)} AS text[]))))"
    if op == "between":
        raise StrategyError("between is only for numeric attributes")
    return f"({col} {'=' if op == 'eq' else '<>'} {p(str(v))})"


def _rule_sql(rule: dict | None, params: dict, n: list[int]) -> str:
    conds = (rule or {}).get("all") or []
    if not conds:
        raise StrategyError("a rule needs at least one condition")
    return "(" + " AND ".join(_cond_sql(c, params, n) for c in conds) + ")"


# --- variants ------------------------------------------------------------------


def list_variants(db: Session, campaign_id: int) -> list[dict]:
    rows = db.execute(text("""
        SELECT cv.*, t.id AS template_id, t.name AS template_name
        FROM campaign.campaign_variants cv
        LEFT JOIN campaign.message_template_versions tv ON tv.id = cv.template_version_id
        LEFT JOIN campaign.message_templates t ON t.id = tv.template_id
        WHERE cv.campaign_id = :c ORDER BY cv.priority, cv.variant_key, cv.channel
    """), {"c": campaign_id}).mappings().all()
    return [{"key": r["variant_key"], "channel": r["channel"], "template_id": r["template_id"],
             "template_version_id": r["template_version_id"], "template_name": r["template_name"],
             "body_preview": r["body"], "variables": r["variables"] or {}, "priority": r["priority"],
             "weight": r["weight"], "is_fallback": r["is_fallback"], "is_control": r["is_control"],
             "series_step": r["series_step"], "rule": r["rule"]} for r in rows]


def validate(campaign, variants: list[dict]) -> None:
    """Structural rules per campaign type (raises StrategyError)."""
    ctype = campaign.campaign_type
    channels = set(campaign.channels or [])
    if not variants:
        if ctype in ("SMART", "AB", "SERIES"):
            raise StrategyError(f"{ctype} campaigns need variants")
        return
    by_key: dict[str, list[dict]] = defaultdict(list)
    for v in variants:
        if v["channel"] not in channels:
            raise StrategyError(f"variant {v['key']} uses channel {v['channel']} which the campaign does not send")
        by_key[v["key"]].append(v)
    for key, vs in by_key.items():
        if key == HOLDOUT:
            raise StrategyError("HOLDOUT is reserved for the A/B holdout group")
        if {x["channel"] for x in vs} != channels:
            raise StrategyError(f"variant {key} needs exactly one message per campaign channel {sorted(channels)}")
        first = vs[0]
        for x in vs[1:]:
            for f in ("priority", "weight", "is_fallback", "is_control", "series_step", "rule"):
                if x.get(f) != first.get(f):
                    raise StrategyError(f"variant {key}: {f} must be the same on every channel")
    heads = [vs[0] for vs in by_key.values()]
    if ctype in ("GENERAL", "LIFECYCLE") and len(heads) != 1:
        raise StrategyError(f"{ctype} campaigns use exactly one variant")
    if ctype == "SMART":
        fallbacks = [h for h in heads if h.get("is_fallback")]
        if len(fallbacks) != 1:
            raise StrategyError("SMART campaigns need exactly one fallback variant (for missing attributes)")
        for h in heads:
            if not h.get("is_fallback"):
                _rule_sql(h.get("rule"), {}, [0])  # validates attributes/operators
            elif h.get("rule"):
                raise StrategyError("the fallback variant has no rule")
    if ctype == "AB":
        if len(heads) < 2:
            raise StrategyError("A/B campaigns compare at least two variants")
        if sum(int(h.get("weight") or 0) for h in heads) != 100:
            raise StrategyError("A/B variant weights must sum to 100")
        holdout = float((campaign.ab_config or {}).get("holdout_pct") or 0)
        if not 0 <= holdout <= 50:
            raise StrategyError("holdout_pct must be between 0 and 50")
    if ctype == "SERIES":
        steps = sorted(int(h.get("series_step") or 0) for h in heads)
        if steps != list(range(1, len(steps) + 1)):
            raise StrategyError("SERIES steps must be numbered 1..n without gaps")
        if int((campaign.series_config or {}).get("step_gap_days") or 0) < 1:
            raise StrategyError("series_config.step_gap_days must be at least 1")


def save_variants(db: Session, campaign, payload: list[dict]) -> list[dict]:
    """Replaces the campaign's variants. Each variant binds an APPROVED
    template version of its channel; the body is snapshotted with static
    variables resolved (per-customer {{zone}} stays for materialisation)."""
    rows = []
    for v in payload:
        key = str(v.get("key") or "").strip().upper()
        if not key:
            raise StrategyError("variant key is required")
        tv = db.execute(text("""
            SELECT tv.id, tv.body, tv.variables, tv.approved_at, t.channel, t.status
            FROM campaign.message_template_versions tv JOIN campaign.message_templates t ON t.id = tv.template_id
            WHERE tv.id = CAST(:v AS bigint)
               OR (CAST(:v AS bigint) IS NULL AND tv.id = (SELECT current_version_id FROM campaign.message_templates
                                                          WHERE id = CAST(:t AS bigint)))
        """), {"v": v.get("template_version_id"), "t": v.get("template_id")}).first()
        if tv is None:
            raise StrategyError(f"variant {key}: template not found")
        if tv.approved_at is None:
            raise StrategyError(f"variant {key}: the template version is not approved")
        if tv.channel != v.get("channel"):
            raise StrategyError(f"variant {key}: template is for {tv.channel}, variant channel is {v.get('channel')}")
        rows.append({"key": key, "channel": v["channel"], "template_version_id": tv.id,
                     "body": ts.resolve_static(tv.body, tv.variables or {}), "variables": tv.variables or {},
                     "priority": int(v.get("priority") if v.get("priority") is not None else 100),
                     "weight": int(v.get("weight") or 0), "is_fallback": bool(v.get("is_fallback")),
                     "is_control": bool(v.get("is_control")),
                     "series_step": int(v["series_step"]) if v.get("series_step") else None,
                     "rule": v.get("rule") or None})
    validate(campaign, rows)
    db.execute(text("DELETE FROM campaign.campaign_variants WHERE campaign_id = :c"), {"c": campaign.id})
    for r in rows:
        db.execute(text("""
            INSERT INTO campaign.campaign_variants (campaign_id, variant_key, channel, template_version_id, body,
                variables, priority, weight, is_fallback, is_control, series_step, rule)
            VALUES (:c, :key, :channel, :template_version_id, :body, CAST(:vars AS jsonb), :priority, :weight,
                    :is_fallback, :is_control, :series_step, CAST(:rule AS jsonb))
        """), {**r, "c": campaign.id, "vars": json.dumps(r["variables"]),
               "rule": json.dumps(r["rule"]) if r["rule"] else None})
    return list_variants(db, campaign.id)


def config_snapshot(db: Session, campaign_id: int) -> list:
    """Approval-hash input: exactly what will be sent to whom."""
    return [[r.variant_key, r.channel, r.template_version_id, r.body, r.priority, r.weight, r.is_fallback,
             r.is_control, r.series_step, r.rule] for r in db.execute(text("""
        SELECT variant_key, channel, template_version_id, body, priority, weight, is_fallback, is_control,
               series_step, rule FROM campaign.campaign_variants WHERE campaign_id = :c
        ORDER BY variant_key, channel"""), {"c": campaign_id}).all()]


# --- assignment ----------------------------------------------------------------


def _heads(db: Session, campaign_id: int) -> list:
    return db.execute(text("""
        SELECT DISTINCT ON (variant_key) variant_key, priority, weight, is_fallback, is_control, series_step, rule
        FROM campaign.campaign_variants WHERE campaign_id = :c ORDER BY variant_key, channel
    """), {"c": campaign_id}).all()


def assignment_expr(db: Session, campaign, *, series_step: int | None = None) -> tuple[str, dict]:
    """SQL expression over the attrs CTE alias ``a`` yielding the variant key
    (NULL = no variant), plus bound params."""
    heads = _heads(db, campaign.id)
    params: dict = {}
    if not heads:
        return "NULL", params
    ctype = campaign.campaign_type
    if ctype == "SMART":
        n = [0]
        ordered = sorted((h for h in heads if not h.is_fallback), key=lambda h: (h.priority, h.variant_key))
        fallback = next((h.variant_key for h in heads if h.is_fallback), None)
        whens = []
        for i, h in enumerate(ordered):
            params[f"k{i}"] = h.variant_key
            whens.append(f"WHEN {_rule_sql(h.rule, params, n)} THEN :k{i}")
        params["kfb"] = fallback
        return f"(CASE {' '.join(whens)} ELSE CAST(:kfb AS text) END)", params
    if ctype == "AB":
        holdout = float((campaign.ab_config or {}).get("holdout_pct") or 0)
        params["cid"] = str(campaign.id)
        bucket = "((abs(hashtextextended(a.msisdn || ':' || :cid, 0)) % 10000) / 100.0)"
        parts, edge = [], holdout
        if holdout > 0:
            parts.append(f"WHEN {bucket} < {holdout} THEN '{HOLDOUT}'")
        arms = sorted(heads, key=lambda h: h.variant_key)
        for i, h in enumerate(arms):
            params[f"ab{i}"] = h.variant_key
            if i == len(arms) - 1:
                parts.append(f"ELSE :ab{i}")
            else:
                edge += h.weight * (100 - holdout) / 100.0
                parts.append(f"WHEN {bucket} < {edge} THEN :ab{i}")
        return f"(CASE {' '.join(parts)} END)", params
    if ctype == "SERIES":
        step = next((h.variant_key for h in heads if h.series_step == series_step), None)
        params["step_key"] = step
        return "CAST(:step_key AS text)", params
    params["only"] = heads[0].variant_key
    return "CAST(:only AS text)", params


def assign_run_variants(db: Session, campaign, run_id: int, *, series_step: int | None) -> dict[str, int]:
    """Sets audience_members.variant_key for the run's eligible members.
    Caller commits. Returns {variant_key|NONE: count}."""
    expr, params = assignment_expr(db, campaign, series_step=series_step)
    members = "SELECT customer_msisdn, zone FROM campaign.audience_members WHERE campaign_run_id = :run_id AND eligible"
    if campaign.campaign_type == "SMART":
        cte = _attrs_cte(members)
    else:
        # Only SMART rules read customer attributes; GENERAL, LIFECYCLE, SERIES
        # and A/B assign from the MSISDN alone. Computing the attributes
        # (correlated lookups per member) took over 6 minutes for 1M members.
        cte = f"a AS (SELECT customer_msisdn AS msisdn, zone FROM ({members}) mem)"
    db.execute(text(f"""
        WITH {cte}
        UPDATE campaign.audience_members am SET variant_key = x.k
        FROM (SELECT a.msisdn, {expr} AS k FROM a) x
        WHERE am.campaign_run_id = :run_id AND am.customer_msisdn = x.msisdn
    """), {**params, "run_id": run_id})
    return {r.k or "NONE": r.n for r in db.execute(text("""
        SELECT variant_key AS k, count(*) AS n FROM campaign.audience_members
        WHERE campaign_run_id = :run_id AND eligible GROUP BY 1"""), {"run_id": run_id}).all()}


def preview(db: Session, campaign) -> dict:
    """Distribution over the campaign base's current members (before
    eligibility), plus rule overlaps (customers matching several rules)."""
    db.execute(text("SET LOCAL statement_timeout = '120s'"))
    heads = _heads(db, campaign.id)
    if not heads:
        return {"total": 0, "by_variant": [], "unmatched": 0, "conflicts": [], "warnings": ["no variants defined"]}
    expr, params = assignment_expr(db, campaign, series_step=1)
    # Every base the campaign draws from; a customer in several counts once.
    member_sql = ("SELECT DISTINCT ON (bm.customer_msisdn) bm.customer_msisdn, bm.territory AS zone "
                  "FROM campaign.base_members bm "
                  "JOIN campaign.base_versions v ON v.id = bm.base_version_id AND v.is_current "
                  "WHERE v.base_id = :base_id OR v.base_id IN (SELECT base_id FROM campaign.campaign_zone_allocations "
                  "WHERE campaign_id = :campaign_id)")
    cte = _attrs_cte(member_sql)
    conflicts, warnings = [], []
    overlap_cols = ""
    rules = []
    if campaign.campaign_type == "SMART":
        n = [1000]
        rules = sorted((h for h in heads if not h.is_fallback), key=lambda h: (h.priority, h.variant_key))
        overlap_cols = ", " + ", ".join(f"({_rule_sql(h.rule, params, n)})::int AS m{i}" for i, h in enumerate(rules))
    rows = db.execute(text(f"""
        WITH {cte}, x AS (SELECT {expr} AS k{overlap_cols} FROM a)
        SELECT k, GROUPING(k) AS g, count(*) AS n{''.join(f', sum(m{i}) AS m{i}' for i in range(len(rules)))}
        {''.join(f', sum(m{i} * m{j}) AS o{i}_{j}' for i in range(len(rules)) for j in range(i + 1, len(rules)))}
        FROM x GROUP BY ROLLUP (k)
    """), {**params, "base_id": campaign.base_id, "campaign_id": campaign.id}).mappings().all()
    total_row = next(r for r in rows if r["g"] == 1)
    by = [{"key": r["k"], "count": r["n"]} for r in rows if r["g"] == 0]
    unmatched = sum(b["count"] for b in by if b["key"] is None)
    by = [b for b in by if b["key"] is not None]
    for i in range(len(rules)):
        for j in range(i + 1, len(rules)):
            both = total_row.get(f"o{i}_{j}") or 0
            if both:
                a, b = rules[i], rules[j]
                conflicts.append({"keys": [a.variant_key, b.variant_key],
                                  "description": f"{both} customers match both rules; {a.variant_key} wins "
                                                 f"(priority {a.priority} before {b.priority})"})
        if rules and (total_row.get(f"m{i}") or 0) == 0:
            warnings.append(f"rule {rules[i].variant_key} matches no customer in the base")
    for i, h in enumerate(rules):
        if any((total_row.get(f"o{j}_{i}") or 0) == (total_row.get(f"m{i}") or 0) > 0 for j in range(i)):
            warnings.append(f"rule {h.variant_key} is fully shadowed by a higher-priority rule")
    return {"total": total_row["n"], "by_variant": by, "unmatched": unmatched, "conflicts": conflicts,
            "warnings": warnings}


def attributes(db: Session) -> list[dict]:
    zones = [r[0] for r in db.execute(text("SELECT code FROM campaign.zone_configs WHERE is_active ORDER BY code"))]
    products = [r[0] for r in db.execute(text("SELECT code FROM campaign.customer_products WHERE is_active "
                                              "ORDER BY code"))]
    have_lifecycle = db.execute(text("SELECT EXISTS (SELECT 1 FROM campaign.customer_lifecycle)")).scalar()
    have_engagement = db.execute(text("SELECT EXISTS (SELECT 1 FROM campaign.customer_engagement)")).scalar()
    out = []
    for key, a in ATTRIBUTES.items():
        values = a.get("values")
        if key == "zone":
            values = zones
        if key == "subscribed_product":
            values = products
        available = not ((key == "lifecycle_stage" and not have_lifecycle)
                         or (key == "engaged_30d" and not have_engagement))
        out.append({"key": key, "label": a["label"], "type": a["type"], "values": values,
                    "coverage_pct": 100.0 if key == "zone" else None, "source": a["source"],
                    "available": available})
    for key, reason in UNAVAILABLE.items():
        out.append({"key": key, "label": key.replace("_", " ").title(), "type": "enum", "values": [],
                    "coverage_pct": 0.0, "source": reason, "available": False})
    return out
