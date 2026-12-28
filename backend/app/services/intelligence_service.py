"""Campaign Intelligence read model (contracts: api_contracts.md).

Reads only campaign-owned projections (run_metrics, attributed_outcomes,
src_*, analytics_watermarks) - never the external source tables.

Definitions (also returned with every metric):
* SENT        - the gateway accepted the submission. It never means delivered
                or read: delivery reports are disabled at the SMSC and are not
                collected. FAILED = definitively rejected; FAILED_UNCONFIRMED =
                outcome unknown until reconciled; SUPPRESSED = never sent.
* contacted   - customer contacts: per run, the distinct customers with a SENT
                message, summed over the period's runs (at most 2 per customer
                per rolling 7 days by the frequency cap).
* attributed  - deterministic last touch from the send: an outcome (activation,
                successful charge, churn, chat/doctor engagement) is credited
                to the latest SENT campaign contact to that customer within the
                attribution window before the event - no reply needed. Each
                source event at most once. Suppressed, failed and unconfirmed
                submissions are never touches. Attributed is NOT causal: only
                an A/B holdout comparison estimates incremental effect.
* post-campaign churn - among contacted customers who were subscribed when
                dispatch started (contact_subscriptions), those with an
                attributed product churn. The audience's non-subscribers are
                never in the denominator.
* revenue     - gross successful billing.icg_payments amounts (whole TZS) of
                attributed charges. No refunds or reversals exist in the source
                and no SMS cost is recorded, so net revenue, cost and ROI are not
                reported.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.analytics import intelligence_refresh as ir
from app.services.campaign_hours import TZ

LOW_SAMPLE = 100
MODEL = "last_confirmed_touch"
_SOURCES = {
    "activations": "Activations (subscription.opt_in_logs)",
    "churn": "Opt-outs / churn (subscription.churn_logs)",
    "charges": "Successful charges (billing.icg_payments)",
    "engagement_chat": "Chat engagement (chat.incoming_sms_logs)",
    "engagement_doctor": "Doctor usage (subscription.subscription_usages)",
    "attribution": "Attribution", "run_metrics": "Run metrics",
}
DEFS = {
    "runs": "Campaign runs dated in the period.",
    "eligible": "Customers selected per run after every exclusion, summed over the period's runs.",
    "contacted": "Customer contacts: per run, distinct customers with a message accepted by the gateway (SENT), "
                 "summed over runs (a customer reached by two runs counts twice). Includes compliance copies.",
    "messages_sent": "Messages accepted by the gateway (SENT). SENT never means delivered or read.",
    "unique_recipients": "Distinct customers with at least one SENT message in the period's runs.",
    "active_campaigns": "Campaigns with at least one SENT message in the period.",
    "subscribers_contacted": "Distinct contacted customers who were subscribed when dispatch started.",
    "churned_subscribers": "Of those, distinct customers with an attributed product churn (post-campaign, not causal).",
    "churn_rate": "Churned subscribers / subscribers contacted.",
    "accepted_rate": "SENT / (SENT + DEAD + FAILED_UNCONFIRMED) messages.",
    "suppressed": "Messages suppressed before sending (DND, subscription, cooldown, frequency cap, ...).",
    "frequency_excluded": "Customers excluded at audience generation by the 2-per-7-days frequency cap.",
    "activations": "Successful activations attributed to a SENT contact (last touch within the window).",
    "conversion_rate": "Attributed activations / customer contacts.",
    "engaged": "Distinct contacted customers with attributed chat or doctor engagement.",
    "engagement_rate": "Engaged customers / customer contacts.",
    "payers": "Distinct customers with an attributed successful charge.",
    "revenue_tzs": "Sum of attributed successful charge amounts (TZS).",
    "revenue_per_contact": "Attributed revenue / customer contacts.",
    "opt_outs": "Distinct customers with an attributed churn / opt-out.",
    "opt_out_rate": "Opt-outs / customer contacts.",
    "sms_cost": "SMS cost.",
    "all_activations": "All successful activations in the period (observed, not attributed).",
}
UNAVAILABLE = {
    "sms_cost": "No SMS tariff or cost data exists in any AfyaCall source.",
}
LABELS = {
    "runs": ("Runs", "count"), "eligible": ("Eligible (per run)", "count"),
    "contacted": ("Customer contacts", "count"),
    "messages_sent": ("Messages accepted", "count"), "accepted_rate": ("Accepted rate", "pct"),
    "suppressed": ("Suppressed", "count"),
    "unique_recipients": ("Unique recipients", "count"), "active_campaigns": ("Active campaigns", "count"),
    "subscribers_contacted": ("Subscribers contacted", "count"),
    "churned_subscribers": ("Post-campaign churn", "count"), "churn_rate": ("Post-campaign churn rate", "pct"),
    "frequency_excluded": ("Frequency-cap suppressions", "count"), "activations": ("New subscriptions", "count"),
    "conversion_rate": ("Conversion rate", "pct"), "engaged": ("Engaged", "count"),
    "engagement_rate": ("Engagement rate", "pct"), "payers": ("Paying customers", "count"),
    "revenue_tzs": ("Attributed revenue", "tzs"), "revenue_per_contact": ("Revenue per contact", "tzs"),
    "opt_outs": ("Opt-outs", "count"), "opt_out_rate": ("Opt-out rate", "pct"), "sms_cost": ("SMS cost", "tzs"),
    "all_activations": ("All activations (observed)", "count"),
}


class Filters:
    def __init__(self, *, from_: date | None = None, to: date | None = None, product_code: str | None = None,
                 zone: str | None = None, campaign_id: int | None = None, channel: str | None = None,
                 campaign_type: str | None = None, intent: str | None = None):
        today = datetime.now(TZ).date()
        self.to = to or today
        self.from_ = from_ or (self.to - timedelta(days=29))
        if self.from_ > self.to:
            raise ValueError("from is after to")
        if (self.to - self.from_).days > 366:
            raise ValueError("the period is limited to 367 days")
        self.product_code, self.zone, self.campaign_id = product_code, zone, campaign_id
        self.channel, self.campaign_type, self.intent = channel, campaign_type, intent

    def params(self) -> dict:
        start = datetime.combine(self.from_, datetime.min.time(), TZ)
        return {"f": self.from_, "t": self.to, "fs": start, "ts": start + timedelta(days=(self.to - self.from_).days + 1),
                "pc": self.product_code, "z": self.zone, "cid": self.campaign_id, "ch": self.channel,
                "ct": self.campaign_type, "it": self.intent}

    # Campaign attribute filters (alias c)
    CAMPAIGN = """(CAST(:cid AS bigint) IS NULL OR c.id = :cid)
        AND (CAST(:pc AS text) IS NULL OR :pc = ANY(c.product_exclusion_codes))
        AND (CAST(:ct AS text) IS NULL OR COALESCE(c.campaign_type, 'GENERAL') = :ct)
        AND (CAST(:it AS text) IS NULL OR COALESCE(c.intent, 'ACQUISITION') = :it)"""
    RUNS = f"""rm.run_date BETWEEN :f AND :t AND {CAMPAIGN}
        AND (CAST(:ch AS text) IS NULL OR rm.by_channel ? :ch)
        AND (CAST(:z AS text) IS NULL OR rm.by_zone ? :z)"""
    OUTCOMES = f"""ao.event_at >= :fs AND ao.event_at < :ts AND {CAMPAIGN}
        AND (CAST(:ch AS text) IS NULL OR ao.channel = :ch)
        AND (CAST(:z AS text) IS NULL OR EXISTS (SELECT 1 FROM campaign.audience_members am
             WHERE am.campaign_run_id = ao.campaign_run_id AND am.customer_msisdn = ao.customer_msisdn AND am.zone = :z))"""


def _num(v):
    return float(v) if v is not None else None


def _rate(a, b):
    return (float(a) / float(b)) if a is not None and b else None


def metric(key: str, value, *, denominator=None) -> dict:
    label, unit = LABELS[key]
    if key in UNAVAILABLE:
        return {"key": key, "label": label, "value": None, "unit": unit, "available": False,
                "reason": UNAVAILABLE[key], "denominator": None, "definition": DEFS[key]}
    return {"key": key, "label": label, "value": _num(value), "unit": unit, "available": True, "reason": None,
            "denominator": _num(denominator), "definition": DEFS[key]}


def meta(db: Session) -> dict:
    wms = {r["source"]: r for r in db.execute(text("SELECT * FROM campaign.analytics_watermarks")).mappings()}
    sources = []
    for key, label in _SOURCES.items():
        w = wms.get(key)
        ok = bool(w and w["last_success_at"] and w["consecutive_failures"] < 3)
        note = None
        if w and w["last_error"]:
            note = f"last refresh failed: {w['last_error']}"
        elif key == "charges":
            note = "Only partitions attached to billing.icg_payments are visible; no refunds are recorded."
        sources.append({"key": key, "label": label, "available": ok,
                        "coverage_from": w["coverage_from"].isoformat() if w and w["coverage_from"] else None,
                        "coverage_to": w["last_success_at"].isoformat() if w and w["last_success_at"] else None,
                        "note": note})
    refreshed = wms.get("attribution", {}).get("last_success_at") if wms.get("attribution") else None
    return {"refreshed_at": refreshed.isoformat() if refreshed else None,
            "attribution_window_days": ir.window_days(db), "attribution_model": MODEL, "sources": sources}


_RUN_AGG = """
    SELECT count(*) AS runs, COALESCE(sum(rm.eligible), 0) AS eligible,
           COALESCE(sum({contacted}), 0) AS contacted, COALESCE(sum({sent}), 0) AS sent,
           COALESCE(sum(rm.dead), 0) AS dead, COALESCE(sum(rm.ambiguous), 0) AS ambiguous,
           COALESCE(sum(rm.suppressed), 0) AS suppressed,
           COALESCE(sum((rm.exclusions ->> 'frequency_cap')::bigint), 0)
               + COALESCE(sum((rm.exclusions ->> 'msg_frequency_cap')::bigint), 0) AS frequency_excluded
    FROM campaign.run_metrics rm JOIN campaign.campaigns c ON c.id = rm.campaign_id
    WHERE {where}
"""
_OUT_AGG = """
    SELECT count(*) FILTER (WHERE ao.outcome_type = 'ACTIVATION') AS activations,
           count(DISTINCT ao.customer_msisdn) FILTER (WHERE ao.outcome_type = 'ENGAGEMENT') AS engaged,
           count(DISTINCT ao.customer_msisdn) FILTER (WHERE ao.outcome_type = 'CHARGE') AS payers,
           COALESCE(sum(ao.amount_tzs) FILTER (WHERE ao.outcome_type = 'CHARGE'), 0) AS revenue,
           count(DISTINCT ao.customer_msisdn) FILTER (WHERE ao.outcome_type = 'CHURN') AS opt_outs
    FROM campaign.attributed_outcomes ao JOIN campaign.campaigns c ON c.id = ao.campaign_id
    WHERE {where}
"""


def _zone_cols(f: Filters) -> dict:
    if f.zone:  # zone-level contact counts from the run rollup
        return {"contacted": "COALESCE((rm.by_zone -> :z ->> 'contacted')::bigint, 0)",
                "sent": "COALESCE((rm.by_zone -> :z ->> 'sent')::bigint, 0)"}
    return {"contacted": "rm.contacted", "sent": "rm.sent"}


def _summary(db: Session, f: Filters, extra_runs: str = "true", extra_out: str = "true") -> dict:
    p = f.params()
    runs = db.execute(text(_RUN_AGG.format(where=f"{Filters.RUNS} AND {extra_runs}", **_zone_cols(f))), p
                      ).mappings().one()
    outs = db.execute(text(_OUT_AGG.format(where=f"{Filters.OUTCOMES} AND {extra_out}")), p).mappings().one()
    return {**runs, **outs}


def _metrics(s: dict, *, all_activations=None) -> list[dict]:
    c = s["contacted"]
    attempted = (s["sent"] or 0) + (s["dead"] or 0) + (s["ambiguous"] or 0)
    out = [metric("runs", s["runs"]), metric("eligible", s["eligible"]), metric("contacted", c),
           metric("messages_sent", s["sent"]), metric("accepted_rate", _rate(s["sent"], attempted),
                                                       denominator=attempted),
           metric("suppressed", s["suppressed"]),
           metric("frequency_excluded", s["frequency_excluded"]), metric("activations", s["activations"]),
           metric("conversion_rate", _rate(s["activations"], c), denominator=c), metric("engaged", s["engaged"]),
           metric("engagement_rate", _rate(s["engaged"], c), denominator=c), metric("payers", s["payers"]),
           metric("revenue_tzs", s["revenue"]), metric("revenue_per_contact", _rate(s["revenue"], c), denominator=c),
           metric("opt_outs", s["opt_outs"]), metric("opt_out_rate", _rate(s["opt_outs"], c), denominator=c),
           metric("sms_cost", None)]
    if all_activations is not None:
        out.append(metric("all_activations", all_activations))
    return out


def _trend(db: Session, f: Filters, extra_runs="true", extra_out="true") -> list[dict]:
    p = f.params()
    zc = _zone_cols(f)
    runs = {r.d: r for r in db.execute(text(f"""
        SELECT rm.run_date AS d, sum({zc['contacted']}) AS contacted, sum({zc['sent']}) AS sent
        FROM campaign.run_metrics rm JOIN campaign.campaigns c ON c.id = rm.campaign_id
        WHERE {Filters.RUNS} AND {extra_runs} GROUP BY 1"""), p)}
    outs = {r.d: r for r in db.execute(text(f"""
        SELECT (ao.event_at AT TIME ZONE 'Africa/Dar_es_Salaam')::date AS d,
               count(*) FILTER (WHERE ao.outcome_type = 'ACTIVATION') AS activations,
               COALESCE(sum(ao.amount_tzs) FILTER (WHERE ao.outcome_type = 'CHARGE'), 0) AS revenue,
               count(*) FILTER (WHERE ao.outcome_type = 'CHURN') AS churn
        FROM campaign.attributed_outcomes ao JOIN campaign.campaigns c ON c.id = ao.campaign_id
        WHERE {Filters.OUTCOMES} AND {extra_out} GROUP BY 1"""), p)}
    out, d = [], f.from_
    while d <= f.to:
        r, o = runs.get(d), outs.get(d)
        out.append({"date": d.isoformat(), "contacted": int(r.contacted or 0) if r else 0,
                    "messages_sent": int(r.sent or 0) if r else 0,
                    "activations": int(o.activations) if o else 0, "revenue_tzs": float(o.revenue) if o else 0.0,
                    "churn": int(o.churn) if o else 0})
        d += timedelta(days=1)
    return out


EXECUTIVE = ("messages_sent", "unique_recipients", "activations", "payers", "revenue_tzs", "churned_subscribers",
             "active_campaigns", "frequency_excluded")


def _reach(db: Session, f: Filters) -> dict:
    return db.execute(text(f"""
        SELECT count(DISTINCT m.customer_msisdn) AS unique_recipients, count(DISTINCT c.id) AS active_campaigns
        FROM campaign.run_metrics rm JOIN campaign.campaigns c ON c.id = rm.campaign_id
        JOIN campaign.messages m ON m.campaign_run_id = rm.campaign_run_id AND m.status = 'SENT'
        WHERE {Filters.RUNS} AND (CAST(:ch AS text) IS NULL OR m.channel = :ch)
          AND (CAST(:z AS text) IS NULL OR EXISTS (SELECT 1 FROM campaign.audience_members am
               WHERE am.campaign_run_id = m.campaign_run_id AND am.customer_msisdn = m.customer_msisdn
                 AND am.zone = :z))"""), f.params()).mappings().one()


def _churn_head(db: Session, f: Filters) -> dict:
    db.execute(text("SET LOCAL statement_timeout = '60s'"))
    return db.execute(text(_churn_cte(f) + """
        SELECT (SELECT count(DISTINCT msisdn) FROM cohort) AS subscribers,
               (SELECT count(DISTINCT msisdn) FROM churned) AS churned"""), f.params()).mappings().one()


def _executive(db: Session, f: Filters, s: dict) -> list[dict]:
    reach, ch = _reach(db, f), _churn_head(db, f)
    by = {m["key"]: m for m in _metrics(s)}
    by["unique_recipients"] = metric("unique_recipients", reach["unique_recipients"])
    by["active_campaigns"] = metric("active_campaigns", reach["active_campaigns"])
    by["churned_subscribers"] = metric("churned_subscribers", ch["churned"], denominator=ch["subscribers"])
    by["churn_rate"] = metric("churn_rate", _rate(ch["churned"], ch["subscribers"]), denominator=ch["subscribers"])
    by["subscribers_contacted"] = metric("subscribers_contacted", ch["subscribers"])
    return [by[k] for k in EXECUTIVE] + [by["churn_rate"], by["subscribers_contacted"]]


def overview(db: Session, f: Filters) -> dict:
    s = _summary(db, f)
    p = f.params()
    all_act = db.execute(text("SELECT count(*) FROM campaign.src_activations WHERE activated_at >= :fs "
                              "AND activated_at < :ts"), p).scalar()
    return {"meta": meta(db), "executive": _executive(db, f, s),
            "metrics": _metrics(s, all_activations=all_act), "trend": _trend(db, f)}


def campaigns(db: Session, f: Filters) -> dict:
    p = f.params()
    zc = _zone_cols(f)
    runs = {r["campaign_id"]: r for r in db.execute(text(f"""
        SELECT rm.campaign_id, count(*) AS runs, sum(rm.eligible) AS eligible, sum({zc['contacted']}) AS contacted,
               sum({zc['sent']}) AS sent, sum(rm.dead) AS dead, sum(rm.ambiguous) AS ambiguous,
               sum(rm.suppressed) AS suppressed,
               sum((SELECT COALESCE(sum((v ->> 'quota')::bigint), 0) FROM jsonb_each(COALESCE(
                    (SELECT s.exclusion_breakdown -> 'zones' FROM campaign.audience_snapshots s
                     WHERE s.campaign_run_id = rm.campaign_run_id), '{{}}')) AS z(k, v))) AS targeted
        FROM campaign.run_metrics rm JOIN campaign.campaigns c ON c.id = rm.campaign_id
        WHERE {Filters.RUNS} GROUP BY 1"""), p).mappings()}
    outs = {r["campaign_id"]: r for r in db.execute(text(f"""
        SELECT ao.campaign_id, {_OUT_AGG.split('SELECT', 1)[1].split('FROM', 1)[0]}
        FROM campaign.attributed_outcomes ao JOIN campaign.campaigns c ON c.id = ao.campaign_id
        WHERE {Filters.OUTCOMES} GROUP BY 1"""), p).mappings()}
    info = {r["id"]: r for r in db.execute(text("""
        SELECT c.id, c.name, COALESCE(c.campaign_type, 'GENERAL') AS campaign_type,
               COALESCE(c.intent, 'ACQUISITION') AS intent, b.name AS base_name, c.product_exclusion_codes, c.channels
        FROM campaign.campaigns c LEFT JOIN campaign.bases b ON b.id = c.base_id
        WHERE c.id = ANY(:ids)"""), {"ids": list(set(runs) | set(outs))}).mappings()}
    db.execute(text("SET LOCAL statement_timeout = '60s'"))
    cohort = {r.cid: r for r in db.execute(text(_churn_cte(f) + """
        SELECT r.campaign_id AS cid, count(DISTINCT co.msisdn) AS subs,
               count(DISTINCT ch.msisdn) AS churned
        FROM cohort co JOIN campaign.campaign_runs r ON r.id = co.rid
        LEFT JOIN churned ch ON ch.rid = co.rid AND ch.msisdn = co.msisdn GROUP BY 1"""), p)}
    rows = []
    for cid in sorted(info, key=lambda i: -(runs.get(i, {}).get("contacted") or 0)):
        r, o, c = runs.get(cid, {}), outs.get(cid, {}), info[cid]
        contacted = int(r.get("contacted") or 0)
        sent, dead, amb = int(r.get("sent") or 0), int(r.get("dead") or 0), int(r.get("ambiguous") or 0)
        revenue = float(o.get("revenue") or 0)
        rows.append({"campaign_id": cid, "campaign_name": c["name"], "campaign_type": c["campaign_type"],
                     "intent": c["intent"], "base_name": c["base_name"],
                     "product_codes": list(c["product_exclusion_codes"] or []), "channels": list(c["channels"] or []),
                     "runs": int(r.get("runs") or 0), "targeted": int(r.get("targeted") or 0),
                     "eligible": int(r.get("eligible") or 0), "contacted": contacted,
                     "accepted_rate": _rate(sent, sent + dead + amb), "failed": dead, "ambiguous": amb,
                     "suppressed": int(r.get("suppressed") or 0), "activations": int(o.get("activations") or 0),
                     "engaged": int(o.get("engaged") or 0), "payers": int(o.get("payers") or 0),
                     "revenue_tzs": revenue, "opt_outs": int(o.get("opt_outs") or 0),
                     "conversion_rate": _rate(o.get("activations"), contacted),
                     "revenue_per_contact": _rate(revenue, contacted),
                     "subscribers_contacted": int(cohort[cid].subs) if cid in cohort else 0,
                     "churned_subscribers": int(cohort[cid].churned) if cid in cohort else 0,
                     "churn_rate": _rate(cohort[cid].churned, cohort[cid].subs) if cid in cohort else None})
    return {"meta": meta(db), "rows": rows}


_EXCL_KEYS = {"dnd": "DND", "already_subscribed": "ALREADY_SUBSCRIBED", "not_subscribed": "NOT_SUBSCRIBED",
              "lifecycle_not_matched": "LIFECYCLE_NOT_MATCHED", "cooldown": "COOLDOWN",
              "frequency_cap": "FREQUENCY_CAP", "rotation_consumed": "ROTATION_CONSUMED"}


def campaign_detail(db: Session, campaign_id: int, f: Filters) -> dict:
    c = db.execute(text("""SELECT c.id, c.name, COALESCE(c.campaign_type, 'GENERAL') AS campaign_type,
                                  COALESCE(c.intent, 'ACQUISITION') AS intent, c.channels, c.product_exclusion_codes,
                                  b.name AS base_name, c.description, c.subscriber_policy, c.message_template,
                                  c.channel_messages
                           FROM campaign.campaigns c LEFT JOIN campaign.bases b ON b.id = c.base_id
                           WHERE c.id = :id"""), {"id": campaign_id}).mappings().first()
    if c is None:
        raise LookupError("campaign not found")
    f.campaign_id = campaign_id
    p = f.params()
    s = _summary(db, f)
    runs = []
    outs_by_run = {r.campaign_run_id: r for r in db.execute(text(f"""
        SELECT ao.campaign_run_id, count(*) FILTER (WHERE ao.outcome_type = 'ACTIVATION') AS activations,
               COALESCE(sum(ao.amount_tzs) FILTER (WHERE ao.outcome_type = 'CHARGE'), 0) AS revenue
        FROM campaign.attributed_outcomes ao JOIN campaign.campaigns c ON c.id = ao.campaign_id
        WHERE {Filters.OUTCOMES} GROUP BY 1"""), p)}
    by_zone: dict[str, dict] = {}
    by_variant: dict[str, dict] = {}
    for r in db.execute(text(f"""
            SELECT rm.* FROM campaign.run_metrics rm JOIN campaign.campaigns c ON c.id = rm.campaign_id
            WHERE {Filters.RUNS} ORDER BY rm.run_date DESC, rm.campaign_run_id DESC"""), p).mappings():
        att = r["sent"] + r["dead"] + r["ambiguous"]
        ex = r["exclusions"] or {}
        o = outs_by_run.get(r["campaign_run_id"])
        runs.append({"run_id": r["campaign_run_id"], "run_date": r["run_date"].isoformat(), "status": r["status"],
                     "eligible": r["eligible"], "contacted": r["contacted"], "messages_sent": r["sent"],
                     "accepted_rate": _rate(r["sent"], att), "failed": r["dead"], "ambiguous": r["ambiguous"],
                     "suppressed": r["suppressed"],
                     "exclusion_breakdown": {v: int(ex.get(k) or 0) for k, v in _EXCL_KEYS.items()},
                     "activations": int(o.activations) if o else 0, "revenue_tzs": float(o.revenue) if o else 0.0,
                     "duration_s": _num(r["duration_s"]), "actual_tps": _num(r["actual_tps"])})
        for k, v in (r["by_zone"] or {}).items():
            z = by_zone.setdefault(k, {"zone": k, "label": k, "eligible": 0, "contacted": 0, "messages_sent": 0})
            z["eligible"] += int(v.get("eligible") or 0)
            z["contacted"] += int(v.get("contacted") or 0)
            z["messages_sent"] += int(v.get("sent") or 0)
        for k, v in (r["by_variant"] or {}).items():
            z = by_variant.setdefault(k, {"variant_key": k, "label": k, "assigned": 0, "contacted": 0,
                                          "messages_sent": 0})
            z["assigned"] += int(v.get("assigned") or 0)
            z["contacted"] += int(v.get("contacted") or 0)
            z["messages_sent"] += int(v.get("sent") or 0)
    for col, store, key in (("am.zone", by_zone, "zone"), ("ao.variant_key", by_variant, "variant_key")):
        join = ("JOIN campaign.audience_members am ON am.campaign_run_id = ao.campaign_run_id "
                "AND am.customer_msisdn = ao.customer_msisdn") if col.startswith("am.") else ""
        for r in db.execute(text(f"""
                SELECT COALESCE({col}, '-') AS k, count(*) FILTER (WHERE ao.outcome_type = 'ACTIVATION') AS a,
                       count(DISTINCT ao.customer_msisdn) FILTER (WHERE ao.outcome_type = 'ENGAGEMENT') AS e,
                       COALESCE(sum(ao.amount_tzs) FILTER (WHERE ao.outcome_type = 'CHARGE'), 0) AS rev,
                       count(DISTINCT ao.customer_msisdn) FILTER (WHERE ao.outcome_type = 'CHURN') AS o
                FROM campaign.attributed_outcomes ao {join} JOIN campaign.campaigns c ON c.id = ao.campaign_id
                WHERE {Filters.OUTCOMES} GROUP BY 1"""), p):
            z = store.setdefault(r.k, {key: r.k, "label": r.k, "contacted": 0, "messages_sent": 0})
            z.update(activations=int(r.a), engaged=int(r.e), revenue_tzs=float(r.rev), opt_outs=int(r.o))
    for store in (by_zone, by_variant):
        for z in store.values():
            for k in ("activations", "engaged", "opt_outs"):
                z.setdefault(k, 0)
            z.setdefault("revenue_tzs", 0.0)
            z["conversion_rate"] = _rate(z["activations"], z["contacted"])
            z["low_sample"] = z["contacted"] < LOW_SAMPLE
    variants = [dict(v) for v in db.execute(text("""
        SELECT v.variant_key, v.channel, v.is_control, v.is_fallback, v.weight, v.series_step,
               COALESCE(tv.body, v.body) AS body, t.name || ' v' || tv.version AS template
        FROM campaign.campaign_variants v
        LEFT JOIN campaign.message_template_versions tv ON tv.id = v.template_version_id
        LEFT JOIN campaign.message_templates t ON t.id = tv.template_id
        WHERE v.campaign_id = :id ORDER BY v.series_step NULLS FIRST, v.variant_key, v.channel"""),
        {"id": campaign_id}).mappings()]
    info = {k: v for k, v in dict(c).items() if k not in ("channel_messages", "message_template")}
    msgs = [{"variant_key": None, "channel": ch, "body": body, "template": None}
            for ch, body in (c["channel_messages"] or {}).items() if isinstance(body, str)]
    if not msgs and c["message_template"]:
        msgs = [{"variant_key": None, "channel": None, "body": c["message_template"], "template": None}]
    return {"meta": meta(db), "campaign": {**info, "channels": list(c["channels"] or []),
                                           "product_codes": list(c["product_exclusion_codes"] or []),
                                           "messages": variants or msgs},
            "metrics": _metrics(s), "executive": _executive(db, f, s), "churn": churn(db, f), "runs": runs, "by_zone": sorted(by_zone.values(), key=lambda z: z["zone"]),
            "by_variant": sorted(by_variant.values(), key=lambda z: z["variant_key"]), "trend": _trend(db, f)}


# --- churn intelligence ------------------------------------------------------------

HORIZONS = (1, 3, 7)
_PRODUCT_OF = """(SELECT p.code FROM campaign.customer_products p
                  WHERE p.is_active AND p.plan_code_pattern IS NOT NULL AND {plan} LIKE p.plan_code_pattern
                  ORDER BY (p.plan_code_pattern = '%'), p.code LIMIT 1)"""


def _churn_cte(f: Filters) -> str:
    """cohort: (run, customer) SENT and subscribed at dispatch start;
    churned: attributed product churn of a cohort member (one row per
    source event and plan, at most one run each)."""
    return f"""
        WITH runs AS (
            SELECT rm.campaign_run_id AS rid FROM campaign.run_metrics rm
            JOIN campaign.campaigns c ON c.id = rm.campaign_id WHERE {Filters.RUNS}),
        sent AS (
            SELECT DISTINCT ON (m.campaign_run_id, m.customer_msisdn) m.campaign_run_id AS rid,
                   m.customer_msisdn AS msisdn, COALESCE(m.variant_key, '-') AS variant_key,
                   m.template_version_id
            FROM campaign.messages m JOIN runs ON runs.rid = m.campaign_run_id
            WHERE m.status = 'SENT' AND (CAST(:ch AS text) IS NULL OR m.channel = :ch)
            ORDER BY m.campaign_run_id, m.customer_msisdn, m.id),
        cohort AS (
            SELECT s.*, COALESCE(am.zone, '-') AS zone, array_agg(cs.product_code) AS products
            FROM sent s
            JOIN campaign.contact_subscriptions cs ON cs.campaign_run_id = s.rid AND cs.customer_msisdn = s.msisdn
            LEFT JOIN campaign.audience_members am ON am.campaign_run_id = s.rid AND am.customer_msisdn = s.msisdn
            WHERE CAST(:z AS text) IS NULL OR am.zone = :z
            GROUP BY s.rid, s.msisdn, s.variant_key, s.template_version_id, am.zone),
        churned AS (
            SELECT ao.source_id, ao.customer_msisdn AS msisdn, ao.campaign_run_id AS rid, ao.plan_code,
                   COALESCE({_PRODUCT_OF.format(plan="ao.plan_code")}, '-') AS product, sc.churn_type,
                   ao.event_at, ao.contacted_at, co.variant_key, co.template_version_id, co.zone,
                   floor(EXTRACT(epoch FROM ao.event_at - ao.contacted_at) / 86400)::int + 1 AS day
            FROM campaign.attributed_outcomes ao
            JOIN cohort co ON co.rid = ao.campaign_run_id AND co.msisdn = ao.customer_msisdn
            JOIN campaign.src_churn sc ON sc.source_id = ao.source_id / 8 AND sc.plan_code = ao.plan_code
            WHERE ao.outcome_type = 'CHURN'
              AND EXISTS (SELECT 1 FROM campaign.customer_products p
                          WHERE p.code = ANY(co.products) AND ao.plan_code LIKE p.plan_code_pattern))
    """


def churn(db: Session, f: Filters) -> dict:
    """Post-campaign (attributed) churn among contacted subscribers of the
    period's runs. Never causal: compare against an A/B holdout for that."""
    p = {**f.params(), "w": ir.window_days(db)}
    db.execute(text("SET LOCAL statement_timeout = '60s'"))
    full = _churn_cte(f)
    # Evaluate the cohort once per request (transaction-scoped temp tables).
    for t in ("sent", "cohort", "churned"):
        db.execute(text(f"DROP TABLE IF EXISTS pg_temp._ci_{t}"))
        db.execute(text(f"CREATE TEMP TABLE _ci_{t} ON COMMIT DROP AS {full} SELECT * FROM {t}"
                        if t != "churned" else
                        f"CREATE TEMP TABLE _ci_{t} ON COMMIT DROP AS {full.replace('JOIN cohort co', 'JOIN _ci_cohort co')} "
                        f"SELECT * FROM {t}"), p)
    cte = "WITH sent AS (SELECT * FROM _ci_sent), cohort AS (SELECT * FROM _ci_cohort), churned AS (SELECT * FROM _ci_churned) "
    head = db.execute(text(cte + """
        SELECT (SELECT count(DISTINCT msisdn) FROM cohort) AS subscribers,
               (SELECT count(DISTINCT msisdn) FROM churned) AS churned,
               (SELECT count(*) FROM churned) AS churn_events,
               (SELECT count(DISTINCT ch.msisdn) FROM churned ch WHERE NOT EXISTS (
                    SELECT 1 FROM campaign.customer_subscription_state s
                    WHERE s.customer_msisdn = ch.msisdn AND s.is_subscribed)) AS customer_level,
               (SELECT count(DISTINCT msisdn) FROM sent) AS contacted_all"""), p).mappings().one()
    subs = int(head["subscribers"])

    def rows(group: str, denom: str | None, *, fill: bool = True) -> list[dict]:
        """denom: SQL over cohort returning (key, distinct subscribers)."""
        out = []
        dq = {str(k): v for k, v in db.execute(text(cte + denom), p).all()} if denom else {}
        for r in db.execute(text(cte + f"SELECT {group} AS k, count(DISTINCT msisdn) AS n, count(*) AS e "
                                       "FROM churned GROUP BY 1 ORDER BY 1"), p):
            d = dq.get(str(r.k)) if denom else None
            out.append({"key": str(r.k), "label": str(r.k), "churned": int(r.n), "events": int(r.e),
                        "subscribers": int(d) if d is not None else None,
                        "churn_rate": _rate(r.n, d), "low_sample": d is not None and d < LOW_SAMPLE})
        for k, d in (dq.items() if fill else ()):  # groups with contacted subscribers and no churn
            if not any(o["key"] == k for o in out):
                out.append({"key": str(k), "label": str(k), "churned": 0, "events": 0, "subscribers": int(d),
                            "churn_rate": 0.0, "low_sample": d < LOW_SAMPLE})
        return sorted(out, key=lambda o: o["key"])

    def per(col: str) -> str:
        return f"SELECT {col} AS k, count(DISTINCT msisdn) FROM cohort GROUP BY 1"

    by_product = rows("product", "SELECT pc, count(DISTINCT msisdn) FROM cohort, unnest(products) AS pc GROUP BY 1",
                      fill=False)
    for o in by_product:  # products with no snapshot of their own have no valid denominator
        if o["subscribers"] is None:
            o["note"] = "Subscription status is projected for another product only: count, no rate."
    by_template = rows("COALESCE(template_version_id::text, '-')", per("COALESCE(template_version_id::text, '-')"))
    labels = dict(db.execute(text("""SELECT v.id::text, t.name || ' v' || v.version
                                     FROM campaign.message_template_versions v
                                     JOIN campaign.message_templates t ON t.id = v.template_id
                                     WHERE v.id::text = ANY(:ks)"""),
                             {"ks": [o["key"] for o in by_template]}).all())
    for o in by_template:
        o["label"] = labels.get(o["key"], "No template" if o["key"] == "-" else o["key"])
    horizons = []
    for h in [h for h in HORIZONS if h <= p["w"]] or [p["w"]]:
        n = db.execute(text(cte + "SELECT count(DISTINCT msisdn) FROM churned WHERE day <= :h"), {**p, "h": h}).scalar()
        horizons.append({"days": h, "churned": int(n), "churn_rate": _rate(n, subs)})
    days = {r.day: r for r in db.execute(text(cte + "SELECT day, count(DISTINCT msisdn) AS n FROM churned "
                                                    "GROUP BY 1"), p)}
    by_day = [{"day": d, "churned": int(days[d].n) if d in days else 0} for d in range(1, p["w"] + 1)]
    mv = db.execute(text(f"""
        WITH runs AS (SELECT rm.campaign_run_id AS rid FROM campaign.run_metrics rm
                      JOIN campaign.campaigns c ON c.id = rm.campaign_id WHERE {Filters.RUNS})
        SELECT count(*) FILTER (WHERE ao.outcome_type = 'ACTIVATION') AS activations,
               count(*) FILTER (WHERE ao.outcome_type = 'ACTIVATION' AND EXISTS (
                   SELECT 1 FROM campaign.src_churn sc WHERE sc.customer_msisdn = ao.customer_msisdn
                     AND sc.plan_code = ao.plan_code AND sc.churned_at < ao.event_at)) AS reactivations,
               count(*) FILTER (WHERE ao.outcome_type = 'CHURN') AS churn_events
        FROM campaign.attributed_outcomes ao JOIN runs ON runs.rid = ao.campaign_run_id
        WHERE ao.outcome_type IN ('ACTIVATION', 'CHURN')
          AND (CAST(:ch AS text) IS NULL OR ao.channel = :ch)"""), p).mappings().one()
    return {
        "meta": meta(db), "window_days": p["w"],
        "subscribers_contacted": subs, "contacted_customers": int(head["contacted_all"]),
        "churned_subscribers": int(head["churned"]), "churn_rate": _rate(head["churned"], subs),
        "churn_events": int(head["churn_events"]), "customer_level_churned": int(head["customer_level"]),
        "horizons": horizons, "by_day": by_day,
        "by_type": rows("churn_type", None), "by_product": by_product,
        "by_variant": rows("variant_key", per("variant_key")), "by_template": by_template,
        "by_zone": rows("zone", per("zone")),
        "movement": {"activations": int(mv["activations"]), "reactivations": int(mv["reactivations"]),
                     "churn_events": int(mv["churn_events"]),
                     "net": int(mv["activations"]) - int(mv["churn_events"])},
        "definitions": {
            "cohort": "Customers with a SENT message who were subscribed (subscription projection, at most 2 h old) "
                      "when the run started dispatching. Customers of the audience who were not subscribers are "
                      "never in the denominator.",
            "churned": "Cohort customers with a successful churn (subscription.churn_logs) of a plan they were "
                       "subscribed to, attributed by last touch within the window after the send. Each churn "
                       "event counts once, for one run. Post-campaign, not causal.",
            "customer_level": "Churned subscribers with no active subscription at the latest projection sync.",
            "by_day": "Day 1 = the first 24 hours after the send.",
            "movement": "Attributed activations minus attributed plan churn events of all contacted customers. "
                        "Reactivation = an activation of a plan the customer had churned before (within the "
                        "projected history, 35 days before go-live onwards).",
            "dnd": "Churn and opt-outs are never DND; DND is only the operator-managed DND lists.",
        },
    }


_GROUPS = {
    # group_by: (key over messages m / campaign c / audience am, key over outcomes ao, label SQL over key k)
    "template": ("COALESCE(m.template_version_id::text, '-')", "COALESCE(ao.template_version_id::text, '-')",
                 "(SELECT t.name || ' v' || v.version FROM campaign.message_template_versions v "
                 "JOIN campaign.message_templates t ON t.id = v.template_id WHERE v.id::text = k)"),
    "variant": ("COALESCE(m.variant_key, '-')", "COALESCE(ao.variant_key, '-')", "k"),
    "campaign_type": ("COALESCE(c.campaign_type, 'GENERAL')", "COALESCE(c.campaign_type, 'GENERAL')", "k"),
    "product": ("COALESCE(c.product_exclusion_codes[1], '-')", "COALESCE(c.product_exclusion_codes[1], '-')", "k"),
    "zone": ("COALESCE(am.zone, '-')", "COALESCE(am.zone, '-')", "k"),
    "hour": ("lpad(extract(hour FROM m.updated_at AT TIME ZONE 'Africa/Dar_es_Salaam')::text, 2, '0') || chr(58) || '00'",
             "lpad(extract(hour FROM ao.contacted_at AT TIME ZONE 'Africa/Dar_es_Salaam')::text, 2, '0') || chr(58) || '00'",
             "k"),
}


def messages(db: Session, f: Filters, group_by: str) -> dict:
    if group_by not in _GROUPS:
        raise ValueError(f"group_by must be one of {sorted(_GROUPS)}")
    mk, ok, label = _GROUPS[group_by]
    p = f.params()
    am_m = ("LEFT JOIN campaign.audience_members am ON am.campaign_run_id = m.campaign_run_id "
            "AND am.customer_msisdn = m.customer_msisdn")
    am_o = ("LEFT JOIN campaign.audience_members am ON am.campaign_run_id = ao.campaign_run_id "
            "AND am.customer_msisdn = ao.customer_msisdn")
    db.execute(text("SET LOCAL statement_timeout = '60s'"))
    contacted = {r.k: r.n for r in db.execute(text(f"""
        SELECT {mk} AS k, count(DISTINCT m.customer_msisdn) AS n
        FROM campaign.run_metrics rm JOIN campaign.campaigns c ON c.id = rm.campaign_id
        JOIN campaign.messages m ON m.campaign_run_id = rm.campaign_run_id AND m.status = 'SENT'
        {am_m if group_by == 'zone' or f.zone else ''}
        WHERE {Filters.RUNS} AND (CAST(:ch AS text) IS NULL OR m.channel = :ch)
          {'AND am.zone = :z' if f.zone else ''}
        GROUP BY 1"""), p)}
    outs = {r.k: r for r in db.execute(text(f"""
        SELECT {ok} AS k, count(*) FILTER (WHERE ao.outcome_type = 'ACTIVATION') AS a,
               count(DISTINCT ao.customer_msisdn) FILTER (WHERE ao.outcome_type = 'ENGAGEMENT') AS e,
               COALESCE(sum(ao.amount_tzs) FILTER (WHERE ao.outcome_type = 'CHARGE'), 0) AS rev,
               count(DISTINCT ao.customer_msisdn) FILTER (WHERE ao.outcome_type = 'CHURN') AS o
        FROM campaign.attributed_outcomes ao JOIN campaign.campaigns c ON c.id = ao.campaign_id
        {am_o if group_by == 'zone' else ''}
        WHERE {Filters.OUTCOMES} GROUP BY 1"""), p)}
    keys = [k for k in set(contacted) | set(outs) if k is not None]
    labels = {}
    if keys and label != "k":
        labels = dict(db.execute(text(f"SELECT k, {label} FROM unnest(CAST(:ks AS text[])) AS k"), {"ks": keys}).all())
    rows = []
    for k in keys:
        n, o = int(contacted.get(k) or 0), outs.get(k)
        a, e = (int(o.a), int(o.e)) if o else (0, 0)
        rev, oo = (float(o.rev), int(o.o)) if o else (0.0, 0)
        label_k = labels.get(k) or ("No template" if group_by == "template" and k == "-" else k)
        rows.append({"key": k, "label": label_k, "sample_size": n, "contacted": n, "activations": a,
                     "conversion_rate": _rate(a, n), "engaged": e, "engagement_rate": _rate(e, n),
                     "revenue_tzs": rev, "revenue_per_contact": _rate(rev, n), "opt_outs": oo,
                     "opt_out_rate": _rate(oo, n), "low_sample": n < LOW_SAMPLE})
    rows.sort(key=lambda r: (-r["contacted"], r["key"]))
    return {"meta": meta(db), "group_by": group_by, "rows": rows}


# --- experiments ---------------------------------------------------------------

_METRIC_BY_INTENT = {"ACQUISITION": "activation", "REACTIVATION": "activation", "RETENTION": "charge",
                     "PROMOTION": "charge", "ENGAGEMENT": "engagement", "AWARENESS": "engagement"}
_OUTCOME_SRC = {
    "activation": "SELECT customer_msisdn, activated_at AS at FROM campaign.src_activations",
    "charge": "SELECT customer_msisdn, charged_at AS at FROM campaign.src_charges",
    "engagement": "SELECT customer_msisdn, first_at AS at FROM campaign.src_engagement_daily",
}
MIN_ARM = 200
MIN_CONVERSIONS = 20


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float | None, float | None]:
    if n <= 0:
        return None, None
    ph = k / n
    den = 1 + z * z / n
    centre = (ph + z * z / (2 * n)) / den
    half = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / den
    return max(0.0, centre - half), min(1.0, centre + half)


def two_prop_p(k1: int, n1: int, k2: int, n2: int) -> float | None:
    if not n1 or not n2:
        return None
    p = (k1 + k2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    if se == 0:
        return 1.0
    z = abs(k1 / n1 - k2 / n2) / se
    return math.erfc(z / math.sqrt(2))


def experiment(db: Session, campaign_id: int) -> dict:
    """Intention-to-treat over assigned customers (holdout included): an
    arm's conversion is the observed outcome within the attribution window
    after its run started - independent of attribution, so the holdout is a
    valid baseline. Never declares a winner on inadequate data."""
    c = db.execute(text("SELECT id, campaign_type, intent, ab_config FROM campaign.campaigns WHERE id = :id"),
                   {"id": campaign_id}).mappings().first()
    if c is None:
        raise LookupError("campaign not found")
    if c["campaign_type"] != "AB":
        raise ValueError("experiments are reported for A/B campaigns")
    mkey = (c["ab_config"] or {}).get("metric") or _METRIC_BY_INTENT.get(c["intent"] or "", "activation")
    if mkey not in _OUTCOME_SRC:
        mkey = "activation"
    w = ir.window_days(db)
    db.execute(text("SET LOCAL statement_timeout = '60s'"))
    rows = db.execute(text(f"""
        WITH arms AS (
            SELECT a.variant_key AS k, a.customer_msisdn AS m, r.started_at
            FROM campaign.audience_members a JOIN campaign.campaign_runs r ON r.id = a.campaign_run_id
            WHERE r.campaign_id = :c AND r.started_at IS NOT NULL AND a.eligible AND a.variant_key IS NOT NULL)
        SELECT k, count(DISTINCT m) AS n,
               count(DISTINCT m) FILTER (WHERE EXISTS (
                   SELECT 1 FROM ({_OUTCOME_SRC[mkey]}) o
                   WHERE o.customer_msisdn = arms.m AND o.at >= arms.started_at
                     AND o.at < arms.started_at + make_interval(days => :w))) AS conv
        FROM arms GROUP BY k ORDER BY k"""), {"c": campaign_id, "w": w}).all()
    controls = {r[0] for r in db.execute(text("SELECT DISTINCT variant_key FROM campaign.campaign_variants "
                                              "WHERE campaign_id = :c AND is_control"), {"c": campaign_id})}
    control = "HOLDOUT" if any(r.k == "HOLDOUT" for r in rows) else next(iter(sorted(controls)), None)
    variants = []
    for r in rows:
        lo, hi = wilson(int(r.conv), int(r.n))
        variants.append({"key": r.k, "is_control": r.k == control, "contacted": int(r.n), "conversions": int(r.conv),
                         "rate": _rate(r.conv, r.n), "ci_low": lo, "ci_high": hi})
    base = next((v for v in variants if v["is_control"]), None)
    total_conv = sum(v["conversions"] for v in variants)
    if base is None or len(variants) < 2:
        concl, note = "INSUFFICIENT_DATA", "No control or holdout group to compare against."
    elif min(v["contacted"] for v in variants) < MIN_ARM or total_conv < MIN_CONVERSIONS:
        concl = "INSUFFICIENT_DATA"
        note = (f"Each group needs at least {MIN_ARM} customers and the test at least {MIN_CONVERSIONS} "
                f"{mkey} outcomes before any difference is interpreted.")
    else:
        ps_ = [two_prop_p(v["conversions"], v["contacted"], base["conversions"], base["contacted"])
               for v in variants if v is not base]
        # Bonferroni across the comparisons with the control.
        sig = [p for p in ps_ if p is not None and p < 0.05 / max(len(ps_), 1)]
        concl = "SIGNIFICANT" if sig else "NO_SIGNIFICANT_DIFFERENCE"
        note = (f"Metric: {mkey} within {w} days of the run start, per assigned customer (intention to treat). "
                "Two-proportion z-test vs control, Bonferroni-corrected at 5%. A significant result is evidence, "
                "not an automatic winner: review before changing allocation.")
    return {"meta": meta(db), "metric": mkey, "variants": variants, "conclusion": concl, "note": note}
