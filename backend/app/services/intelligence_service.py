"""Campaign Intelligence read model (contracts: api_contracts.md).

Reads only campaign-owned projections (run_metrics, attributed_outcomes,
src_*, analytics_watermarks) - never the external source tables.

Definitions (also returned with every metric):
* contacted   - customer contacts: per run, the distinct customers with a
                message the gateway accepted (SENT), summed over the
                period's runs (a customer reached by two runs counts twice;
                at most 2 per 7 days by the frequency cap). Acceptance is not
                handset delivery: operator delivery reports are not collected.
* accepted rate - SENT / (SENT + DEAD + FAILED_UNCONFIRMED) messages.
* attributed  - deterministic last confirmed touch: an outcome (activation,
                successful charge, churn, chat/doctor engagement) is credited
                to the latest CONTACTED campaign message to that customer in
                the attribution window before the event; each source event at
                most once. Attributed is NOT causal: only an A/B holdout
                comparison (experiments) estimates incremental effect.
* revenue     - sum of successful billing.icg_payments amounts (whole TZS) of
                attributed charges. No SMS cost is recorded anywhere, so cost
                and ROI are reported unavailable rather than estimated.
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
    "consent": "Consent / DND (customer.customers, customer.blacklists)",
    "attribution": "Attribution", "run_metrics": "Run metrics",
}
DEFS = {
    "runs": "Campaign runs dated in the period.",
    "eligible": "Customers selected per run after every exclusion, summed over the period's runs.",
    "contacted": "Customer contacts: per run, distinct customers with a message accepted by the gateway (SENT), "
                 "summed over runs (a customer reached by two runs counts twice). Includes compliance copies.",
    "messages_sent": "Messages accepted by the gateway (SENT). Not handset delivery.",
    "accepted_rate": "SENT / (SENT + DEAD + FAILED_UNCONFIRMED) messages.",
    "delivered_rate": "Handset delivery rate.",
    "suppressed": "Messages suppressed before sending (DND, subscription, cooldown, frequency cap, ...).",
    "frequency_excluded": "Customers excluded at audience generation by the 2-per-7-days frequency cap.",
    "activations": "Activations attributed to a campaign contact (last confirmed touch within the window).",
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
    "delivered_rate": "Operator delivery reports are not collected; only gateway acceptance is known.",
    "sms_cost": "No SMS tariff or cost data exists in any AfyaCall source.",
}
LABELS = {
    "runs": ("Runs", "count"), "eligible": ("Eligible (per run)", "count"),
    "contacted": ("Customer contacts", "count"),
    "messages_sent": ("Messages accepted", "count"), "accepted_rate": ("Accepted rate", "pct"),
    "delivered_rate": ("Delivered rate", "pct"), "suppressed": ("Suppressed", "count"),
    "frequency_excluded": ("Frequency-capped", "count"), "activations": ("Attributed activations", "count"),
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
           metric("delivered_rate", None), metric("suppressed", s["suppressed"]),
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
               COALESCE(sum(ao.amount_tzs) FILTER (WHERE ao.outcome_type = 'CHARGE'), 0) AS revenue
        FROM campaign.attributed_outcomes ao JOIN campaign.campaigns c ON c.id = ao.campaign_id
        WHERE {Filters.OUTCOMES} AND {extra_out} GROUP BY 1"""), p)}
    out, d = [], f.from_
    while d <= f.to:
        r, o = runs.get(d), outs.get(d)
        out.append({"date": d.isoformat(), "contacted": int(r.contacted or 0) if r else 0,
                    "messages_sent": int(r.sent or 0) if r else 0,
                    "activations": int(o.activations) if o else 0, "revenue_tzs": float(o.revenue) if o else 0.0})
        d += timedelta(days=1)
    return out


def overview(db: Session, f: Filters) -> dict:
    s = _summary(db, f)
    p = f.params()
    all_act = db.execute(text("SELECT count(*) FROM campaign.src_activations WHERE activated_at >= :fs "
                              "AND activated_at < :ts"), p).scalar()
    return {"meta": meta(db), "metrics": _metrics(s, all_activations=all_act), "trend": _trend(db, f)}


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
                     "revenue_per_contact": _rate(revenue, contacted)})
    return {"meta": meta(db), "rows": rows}


_EXCL_KEYS = {"dnd": "DND", "already_subscribed": "ALREADY_SUBSCRIBED", "not_subscribed": "NOT_SUBSCRIBED",
              "lifecycle_not_matched": "LIFECYCLE_NOT_MATCHED", "cooldown": "COOLDOWN",
              "frequency_cap": "FREQUENCY_CAP", "rotation_consumed": "ROTATION_CONSUMED"}


def campaign_detail(db: Session, campaign_id: int, f: Filters) -> dict:
    c = db.execute(text("""SELECT c.id, c.name, COALESCE(c.campaign_type, 'GENERAL') AS campaign_type,
                                  COALESCE(c.intent, 'ACQUISITION') AS intent, c.channels, c.product_exclusion_codes,
                                  b.name AS base_name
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
    return {"meta": meta(db), "campaign": {**dict(c), "channels": list(c["channels"] or []),
                                           "product_codes": list(c["product_exclusion_codes"] or [])},
            "metrics": _metrics(s), "runs": runs, "by_zone": sorted(by_zone.values(), key=lambda z: z["zone"]),
            "by_variant": sorted(by_variant.values(), key=lambda z: z["variant_key"]), "trend": _trend(db, f)}


_GROUPS = {
    # group_by: (key over messages m / campaign c / audience am, key over outcomes ao, label SQL over key k)
    "template": ("m.template_version_id::text", "ao.template_version_id::text",
                 "(SELECT t.name || ' v' || v.version FROM campaign.message_template_versions v "
                 "JOIN campaign.message_templates t ON t.id = v.template_id WHERE v.id::text = k)"),
    "variant": ("COALESCE(m.variant_key, '-')", "COALESCE(ao.variant_key, '-')", "k"),
    "campaign_type": ("COALESCE(c.campaign_type, 'GENERAL')", "COALESCE(c.campaign_type, 'GENERAL')", "k"),
    "product": ("COALESCE(c.product_exclusion_codes[1], '-')", "COALESCE(c.product_exclusion_codes[1], '-')", "k"),
    "zone": ("COALESCE(am.zone, '-')", "COALESCE(am.zone, '-')", "k"),
    "hour": ("lpad(extract(hour FROM m.updated_at AT TIME ZONE 'Africa/Dar_es_Salaam')::text, 2, '0') || ':00'",
             "lpad(extract(hour FROM ao.contacted_at AT TIME ZONE 'Africa/Dar_es_Salaam')::text, 2, '0') || ':00'",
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
          AND (CAST(:z AS text) IS NULL OR am.zone = :z)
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
        rows.append({"key": k, "label": labels.get(k) or k, "sample_size": n, "contacted": n, "activations": a,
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
