"""Incremental Campaign Intelligence projections (migration 0018).

Every job reads external AfyaCall tables READ-ONLY, in bounded batches,
from a stored watermark (id cursors; daily partitions for billing), so
dashboards never scan source tables and a refresh never holds long locks.
Each job commits its own progress; a failing job records the error and
the others continue. Runs in worker-analytics under an advisory lock.

Sources and semantics (verified against production 2026-12-28):
- activations: subscription.opt_in_logs, status SUCCESS, created_at timestamptz
- churn:       subscription.churn_logs, status SUCCESS, created_at timestamp (EAT), unnest(plan_codes)
- charges:     billing.icg_payments, status SUCCESS, amount = whole TZS (incl.
               partial fallback charges); created_at timestamp (EAT); no refunds or
               reversals exist in the source
- engagement:  chat.incoming_sms_logs (msisdn '+255...' normalised), subscription.subscription_usages
- consent:     customer.customers.dnd_enabled, customer.blacklists.active -> system DND list
"""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.core.logging import get_logger
from app.observability import metrics

logger = get_logger(component="analytics_refresh")

LOCK_KEY = 0x434901
BATCH = 20_000
BACKFILL_DAYS = 35
TIME_BUDGET_S = 120
MAX_WINDOW_DAYS = 30
LATE_DAYS = 3
SYSTEM_DND_LIST = "AfyaCall customer consent (system: customer.customers / customer.blacklists)"
_VALID = "'^255[0-9]{9}$'"
TZ = "Africa/Dar_es_Salaam"
CONSENT_MAX = 200_000


def _wm(c, source: str) -> dict:
    row = c.execute(text("SELECT * FROM campaign.analytics_watermarks WHERE source = :s"), {"s": source}).mappings().first()
    if row is None:
        c.execute(text("INSERT INTO campaign.analytics_watermarks (source) VALUES (:s) ON CONFLICT DO NOTHING"),
                  {"s": source})
        return {"source": source, "last_id": 0, "last_day": None, "coverage_from": None}
    return dict(row)


def _save(c, source: str, *, last_id=None, last_day=None, rows=0, coverage_from=None) -> None:
    c.execute(text("""
        UPDATE campaign.analytics_watermarks
        SET last_id = COALESCE(:id, last_id), last_day = COALESCE(:day, last_day), rows_total = rows_total + :n,
            coverage_from = COALESCE(coverage_from, :cov), last_success_at = now(), last_attempt_at = now(),
            last_error = NULL, consecutive_failures = 0
        WHERE source = :s
    """), {"s": source, "id": last_id, "day": last_day, "n": rows, "cov": coverage_from})


def _fail(engine: Engine, source: str, exc: Exception) -> None:
    with engine.begin() as c:
        c.execute(text("INSERT INTO campaign.analytics_watermarks (source) VALUES (:s) ON CONFLICT DO NOTHING"),
                  {"s": source})
        c.execute(text("""UPDATE campaign.analytics_watermarks SET last_attempt_at = now(), last_error = :e,
                              consecutive_failures = consecutive_failures + 1 WHERE source = :s"""),
                  {"s": source, "e": f"{type(exc).__name__}: {str(exc).splitlines()[0][:200]}"})


def _first_id_since(c, table: str, ts_col: str, since: datetime) -> int:
    """Binary search over the primary key for the first id at/after
    ``since`` - for sources whose timestamp column is not indexed."""
    lo, hi = c.execute(text(f"SELECT min(id), max(id) FROM {table}")).one()
    if lo is None:
        return 0
    while lo < hi:
        mid = (lo + hi) // 2
        ts = c.execute(text(f"SELECT {ts_col} FROM {table} WHERE id >= :m ORDER BY id LIMIT 1"), {"m": mid}).scalar()
        if ts is not None and ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone(timedelta(hours=3)))  # EAT local timestamp
        if ts is None or ts >= since:
            hi = mid
        else:
            lo = mid + 1
    return max(lo - 1, 0)


def _since() -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=BACKFILL_DAYS)


# --- jobs ------------------------------------------------------------------------


def job_activations(c) -> int:
    wm = _wm(c, "activations")
    last = wm["last_id"] or _first_id_since(c, "subscription.opt_in_logs", "created_at", _since())
    rows = c.execute(text("""
        SELECT id, msisdn, plan_code, created_at FROM subscription.opt_in_logs
        WHERE id > :last AND status = 'SUCCESS' ORDER BY id LIMIT :b"""), {"last": last, "b": BATCH}).all()
    if not rows:
        _save(c, "activations", last_id=last, coverage_from=_since())
        return 0
    ids, ms, plans, ats = zip(*[(r.id, r.msisdn, r.plan_code or "", r.created_at) for r in rows])
    c.execute(text(f"""
        WITH k AS (SELECT * FROM unnest(CAST(:ids AS bigint[]), CAST(:ms AS text[]), CAST(:plans AS text[]),
                                        CAST(:ats AS timestamptz[])) AS k(id, m, p, at) WHERE k.m ~ {_VALID}),
        ins AS (INSERT INTO campaign.src_activations (source_id, customer_msisdn, plan_code, activated_at)
                SELECT id, m, p, at FROM k ON CONFLICT DO NOTHING RETURNING 1)
        INSERT INTO campaign.customer_lifecycle (customer_msisdn, plan_code, first_activated_at, last_activated_at)
        SELECT m, p, min(at), max(at) FROM k GROUP BY m, p
        ON CONFLICT (customer_msisdn, plan_code) DO UPDATE
        SET first_activated_at = LEAST(campaign.customer_lifecycle.first_activated_at, EXCLUDED.first_activated_at),
            last_activated_at = GREATEST(campaign.customer_lifecycle.last_activated_at, EXCLUDED.last_activated_at),
            updated_at = now()
    """), {"ids": list(ids), "ms": list(ms), "plans": list(plans), "ats": list(ats)})
    _save(c, "activations", last_id=ids[-1], rows=len(rows), coverage_from=_since())
    return len(rows)


def job_churn(c) -> int:
    wm = _wm(c, "churn")
    last = wm["last_id"] or _first_id_since(c, "subscription.churn_logs", "created_at", _since())
    rows = c.execute(text(f"""
        SELECT id, customer_msisdn, churn_type, channel, created_at AT TIME ZONE '{TZ}' AS at,
               COALESCE(plan_codes, ARRAY[]::varchar[]) AS plans
        FROM subscription.churn_logs WHERE id > :last AND status = 'SUCCESS' ORDER BY id LIMIT :b"""),
        {"last": last, "b": BATCH}).all()
    if not rows:
        _save(c, "churn", last_id=last, coverage_from=_since())
        return 0
    flat = [(r.id, r.customer_msisdn, p or "", r.churn_type, r.channel, r.at) for r in rows for p in (r.plans or [""])]
    ids, ms, plans, types, chans, ats = (list(x) for x in zip(*flat))
    c.execute(text(f"""
        WITH k AS (SELECT * FROM unnest(CAST(:ids AS bigint[]), CAST(:ms AS text[]), CAST(:plans AS text[]),
                                        CAST(:types AS text[]), CAST(:chans AS text[]), CAST(:ats AS timestamptz[]))
                   AS k(id, m, p, t, ch, at) WHERE k.m ~ {_VALID}),
        ins AS (INSERT INTO campaign.src_churn (source_id, plan_code, customer_msisdn, churn_type, channel, churned_at)
                SELECT id, p, m, t, ch, at FROM k ON CONFLICT DO NOTHING RETURNING 1)
        INSERT INTO campaign.customer_lifecycle (customer_msisdn, plan_code, last_churned_at, last_churn_type)
        SELECT DISTINCT ON (m, p) m, p, at, t FROM k ORDER BY m, p, at DESC
        ON CONFLICT (customer_msisdn, plan_code) DO UPDATE
        SET last_churn_type = CASE WHEN EXCLUDED.last_churned_at >= COALESCE(campaign.customer_lifecycle.last_churned_at,
                                       '-infinity') THEN EXCLUDED.last_churn_type
                                   ELSE campaign.customer_lifecycle.last_churn_type END,
            last_churned_at = GREATEST(campaign.customer_lifecycle.last_churned_at, EXCLUDED.last_churned_at),
            updated_at = now()
    """), {"ids": ids, "ms": ms, "plans": plans, "types": types, "chans": chans, "ats": ats})
    _save(c, "churn", last_id=rows[-1].id, rows=len(rows), coverage_from=_since())
    return len(rows)


def _charges_day(c, day: date, after_id: int) -> list:
    return c.execute(text(f"""
        SELECT id, msisdn, plan_code, amount, is_fallback_charge, payment_channel,
               created_at AT TIME ZONE '{TZ}' AS at
        FROM billing.icg_payments
        WHERE status = 'SUCCESS' AND created_at >= CAST(:d AS timestamp) AND created_at < CAST(:d AS timestamp) + interval '1 day'
          AND id > :after ORDER BY id LIMIT :b"""), {"d": day, "after": after_id, "b": BATCH}).all()


def _store_charges(c, rows) -> None:
    if not rows:
        return
    c.execute(text(f"""
        WITH k AS (SELECT * FROM unnest(CAST(:ids AS bigint[]), CAST(:ms AS text[]), CAST(:plans AS text[]),
                                        CAST(:amts AS numeric[]), CAST(:fb AS boolean[]), CAST(:ch AS text[]),
                                        CAST(:ats AS timestamptz[])) AS k(id, m, p, a, fb, ch, at)
                   WHERE k.m ~ {_VALID} AND k.a IS NOT NULL),
        ins AS (INSERT INTO campaign.src_charges (source_id, customer_msisdn, plan_code, amount_tzs, is_fallback,
                                                  payment_channel, charged_at)
                SELECT id, m, p, a, COALESCE(fb, false), ch, at FROM k ON CONFLICT DO NOTHING RETURNING 1)
        INSERT INTO campaign.customer_lifecycle (customer_msisdn, plan_code, last_charge_at)
        SELECT m, COALESCE(p, ''), max(at) FROM k GROUP BY m, COALESCE(p, '')
        ON CONFLICT (customer_msisdn, plan_code) DO UPDATE
        SET last_charge_at = GREATEST(campaign.customer_lifecycle.last_charge_at, EXCLUDED.last_charge_at),
            updated_at = now()
    """), {"ids": [r.id for r in rows], "ms": [r.msisdn for r in rows], "plans": [r.plan_code for r in rows],
           "amts": [r.amount for r in rows], "fb": [r.is_fallback_charge for r in rows],
           "ch": [r.payment_channel for r in rows], "ats": [r.at for r in rows]})


def job_charges(c) -> int:
    """One daily partition at a time (id cursor within the day). The
    previous day is re-read once per hour for late PROCESSING->SUCCESS."""
    wm = _wm(c, "charges")
    today = datetime.now(timezone(timedelta(hours=3))).date()
    day = wm["last_day"] or (today - timedelta(days=BACKFILL_DAYS))
    last = wm["last_id"] or 0
    rows = _charges_day(c, day, last)
    _store_charges(c, rows)
    if len(rows) == BATCH:
        _save(c, "charges", last_id=rows[-1].id, last_day=day, rows=len(rows), coverage_from=_since())
        return len(rows)
    if day < today:
        c.execute(text("UPDATE campaign.analytics_watermarks SET last_id = 0, last_day = :d WHERE source = 'charges'"),
                  {"d": day + timedelta(days=1)})
        _save(c, "charges", rows=len(rows), coverage_from=_since())
        return len(rows), True  # day complete: continue with the next day in this pass
    else:
        _save(c, "charges", last_id=rows[-1].id if rows else last, last_day=day, rows=len(rows),
              coverage_from=_since())
    return len(rows)


def job_charges_late(c) -> int:
    wm = _wm(c, "charges_late")
    today = datetime.now(timezone(timedelta(hours=3))).date()
    if wm.get("last_day") == today:
        return 0
    n, after = 0, 0
    while True:  # yesterday, bounded by its size (~40-50k successes/day)
        rows = _charges_day(c, today - timedelta(days=1), after)
        _store_charges(c, rows)
        n += len(rows)
        if len(rows) < BATCH:
            break
        after = rows[-1].id
    _save(c, "charges_late", last_day=today, rows=n)
    return n


def job_engagement(c) -> int:
    wm = _wm(c, "engagement_chat")
    if not wm["last_id"]:
        # Ordered by the indexed created_at (min(id) scans the primary key: ~9 s in production).
        start = c.execute(text("SELECT id FROM chat.incoming_sms_logs WHERE created_at >= :s "
                               "ORDER BY created_at LIMIT 1"), {"s": _since()}).scalar()
        last = (start or 1) - 1
    else:
        last = wm["last_id"]
    rows = c.execute(text("""
        SELECT id, regexp_replace(msisdn, '^\\+', '') AS m, created_at FROM chat.incoming_sms_logs
        WHERE id > :last ORDER BY id LIMIT :b"""), {"last": last, "b": BATCH}).all()
    if rows:
        c.execute(text(f"""
            WITH k AS (SELECT * FROM unnest(CAST(:ms AS text[]), CAST(:ats AS timestamptz[])) AS k(m, at)
                       WHERE k.m ~ {_VALID}),
            d AS (SELECT m, (at AT TIME ZONE '{TZ}')::date AS day, count(*) AS n, min(at) AS first_at, max(at) AS last_at
                  FROM k GROUP BY 1, 2),
            up AS (INSERT INTO campaign.src_engagement_daily (customer_msisdn, day, chat_messages, first_at)
                   SELECT m, day, n, first_at FROM d
                   ON CONFLICT (customer_msisdn, day) DO UPDATE
                   SET chat_messages = campaign.src_engagement_daily.chat_messages + EXCLUDED.chat_messages,
                       first_at = LEAST(campaign.src_engagement_daily.first_at, EXCLUDED.first_at)
                   RETURNING 1)
            INSERT INTO campaign.customer_engagement (customer_msisdn, last_engaged_at)
            SELECT m, max(last_at) FROM d GROUP BY m
            ON CONFLICT (customer_msisdn) DO UPDATE
            SET last_engaged_at = GREATEST(campaign.customer_engagement.last_engaged_at, EXCLUDED.last_engaged_at)
        """), {"ms": [r.m for r in rows], "ats": [r.created_at for r in rows]})
    _save(c, "engagement_chat", last_id=rows[-1].id if rows else last, rows=len(rows), coverage_from=_since())
    n = len(rows)

    wm = _wm(c, "engagement_doctor")
    rows = c.execute(text("""
        SELECT id, msisdn, usage_date, COALESCE(amount_used, 0) AS secs FROM subscription.subscription_usages
        WHERE id > :last AND usage_date >= :since ORDER BY id LIMIT :b"""),
        {"last": wm["last_id"] or 0, "since": _since().date(), "b": BATCH}).all()
    if rows:
        c.execute(text(f"""
            WITH k AS (SELECT * FROM unnest(CAST(:ms AS text[]), CAST(:days AS date[]), CAST(:secs AS int[]))
                       AS k(m, day, s) WHERE k.m ~ {_VALID}),
            d AS (SELECT m, day, sum(s) AS s FROM k GROUP BY 1, 2),
            up AS (INSERT INTO campaign.src_engagement_daily (customer_msisdn, day, doctor_seconds, first_at)
                   SELECT m, day, s, (day::timestamp AT TIME ZONE '{TZ}') FROM d
                   ON CONFLICT (customer_msisdn, day) DO UPDATE
                   SET doctor_seconds = campaign.src_engagement_daily.doctor_seconds + EXCLUDED.doctor_seconds
                   RETURNING 1)
            INSERT INTO campaign.customer_engagement (customer_msisdn, last_engaged_at)
            SELECT m, max(day)::timestamp AT TIME ZONE '{TZ}' FROM d GROUP BY m
            ON CONFLICT (customer_msisdn) DO UPDATE
            SET last_engaged_at = GREATEST(campaign.customer_engagement.last_engaged_at, EXCLUDED.last_engaged_at)
        """), {"ms": [r.msisdn for r in rows], "days": [r.usage_date for r in rows], "secs": [r.secs for r in rows]})
        _save(c, "engagement_doctor", last_id=rows[-1].id, rows=len(rows), coverage_from=_since())
    else:
        _save(c, "engagement_doctor")
    return n + len(rows)


def job_consent(c) -> int:
    """customer.customers.dnd_enabled and active customer.blacklists entries
    become active records of a system DND list (honoured everywhere DND is)."""
    _wm(c, "consent")
    lid = c.execute(text("SELECT id FROM campaign.dnd_lists WHERE name = :n AND version = 1"),
                    {"n": SYSTEM_DND_LIST}).scalar()
    if lid is None:
        lid = c.execute(text("INSERT INTO campaign.dnd_lists (name, version, is_active, effective_from) "
                             "VALUES (:n, 1, true, now()) RETURNING id"), {"n": SYSTEM_DND_LIST}).scalar()
    src = [r[0] for r in c.execute(text(f"""
        SELECT DISTINCT m FROM (
            SELECT regexp_replace(msisdn, '^\\+', '') AS m FROM customer.customers WHERE dnd_enabled
            UNION ALL
            SELECT regexp_replace(msisdn, '^\\+', '') FROM customer.blacklists WHERE active AND removed_at IS NULL
        ) x WHERE m ~ {_VALID}
        LIMIT {CONSENT_MAX + 1}"""))]
    if len(src) > CONSENT_MAX:  # never deactivate from a truncated read
        raise RuntimeError(f"consent source exceeds {CONSENT_MAX} rows; sync needs paging")
    c.execute(text("""
        INSERT INTO campaign.dnd_records (dnd_list_id, customer_msisdn, is_active)
        SELECT :l, m, true FROM unnest(CAST(:ms AS text[])) AS m
        ON CONFLICT (dnd_list_id, customer_msisdn) DO UPDATE SET is_active = true
    """), {"l": lid, "ms": src})
    c.execute(text("""UPDATE campaign.dnd_records SET is_active = false
                      WHERE dnd_list_id = :l AND is_active AND NOT (customer_msisdn = ANY(CAST(:ms AS text[])))"""),
              {"l": lid, "ms": src})
    _save(c, "consent", rows=0)
    c.execute(text("UPDATE campaign.analytics_watermarks SET rows_total = :n WHERE source = 'consent'"),
              {"n": len(src)})
    return len(src)


def window_days(c) -> int:
    v = c.execute(text("SELECT value FROM campaign.system_settings WHERE key = 'attribution_window_days'")).scalar()
    try:
        return max(1, min(int(v), MAX_WINDOW_DAYS))
    except (TypeError, ValueError):
        return 7


_ATTR_SOURCES = {
    # outcome_type: (source SQL with columns source_id, customer_msisdn, event_at, plan_code, amount_tzs)
    "ACTIVATION": "SELECT source_id, customer_msisdn, activated_at AS event_at, plan_code, NULL::numeric AS amount_tzs "
                  "FROM campaign.src_activations WHERE activated_at > :since",
    "CHARGE": "SELECT source_id, customer_msisdn, charged_at AS event_at, plan_code, amount_tzs "
              "FROM campaign.src_charges WHERE charged_at > :since",
    # churn_logs rows carry 1-3 plan codes: one outcome per (row, plan)
    "CHURN": "SELECT source_id * 8 + row_number() OVER (PARTITION BY source_id ORDER BY plan_code) - 1 AS source_id, "
             "customer_msisdn, churned_at AS event_at, plan_code, NULL::numeric AS amount_tzs FROM campaign.src_churn "
             "WHERE churned_at > :since",
    "ENGAGEMENT": "SELECT hashtextextended(customer_msisdn || ':' || day, 0) AS source_id, customer_msisdn, "
                  "first_at AS event_at, NULL::text AS plan_code, NULL::numeric AS amount_tzs FROM campaign.src_engagement_daily "
                  "WHERE first_at > :since",
}


def job_attribution(c) -> int:
    """Last confirmed touch within the window before the event; each event
    is attributed at most once (primary key), never to two campaigns."""
    w = window_days(c)
    _wm(c, "attribution")
    since = datetime.now(timezone.utc) - timedelta(days=w + LATE_DAYS)
    total = 0
    for otype, src in _ATTR_SOURCES.items():
        total += c.execute(text(f"""
            INSERT INTO campaign.attributed_outcomes
                (outcome_type, source_id, customer_msisdn, event_at, plan_code, amount_tzs, campaign_id,
                 campaign_run_id, message_id, channel, variant_key, template_version_id, contacted_at, window_days)
            SELECT :t, e.source_id, e.customer_msisdn, e.event_at, e.plan_code, e.amount_tzs, r.campaign_id,
                   t.campaign_run_id, t.message_id, t.channel, m.variant_key, m.template_version_id, t.contacted_at, :w
            FROM ({src}) e
            JOIN LATERAL (
                SELECT cf.campaign_run_id, cf.message_id, cf.channel, cf.contacted_at
                FROM campaign.contact_frequency cf
                WHERE cf.customer_msisdn = e.customer_msisdn AND cf.state = 'CONTACTED'
                  AND cf.campaign_run_id IS NOT NULL
                  AND cf.contacted_at <= e.event_at AND cf.contacted_at > e.event_at - make_interval(days => :w)
                ORDER BY cf.contacted_at DESC, cf.id DESC LIMIT 1
            ) t ON true
            JOIN campaign.campaign_runs r ON r.id = t.campaign_run_id
            LEFT JOIN campaign.messages m ON m.campaign_run_id = t.campaign_run_id AND m.id = t.message_id
            ON CONFLICT (outcome_type, source_id) DO NOTHING
        """), {"t": otype, "w": w, "since": since}).rowcount
    _save(c, "attribution", rows=total)
    return total


def job_run_metrics(c) -> int:
    runs = [r[0] for r in c.execute(text("""
        SELECT r.id FROM campaign.campaign_runs r LEFT JOIN campaign.run_metrics rm ON rm.campaign_run_id = r.id
        WHERE r.status IN ('RUNNING','PAUSED') OR rm.campaign_run_id IS NULL
           OR (r.completed_at IS NOT NULL AND r.completed_at > rm.refreshed_at - interval '10 minutes')
           OR r.updated_at > rm.refreshed_at
        ORDER BY r.id DESC LIMIT 50"""))]
    for rid in runs:
        refresh_run_metrics(c, rid)
    _wm(c, "run_metrics")
    _save(c, "run_metrics", rows=len(runs))
    return len(runs)


def refresh_run_metrics(c, rid: int) -> None:
    c.execute(text("""
        INSERT INTO campaign.run_metrics (campaign_run_id, campaign_id, run_date, status, eligible, messages,
            unique_recipients, contacted, sent, dead, ambiguous, suppressed, retried, exclusions, by_variant, by_zone, by_channel,
            first_attempt_at, last_attempt_at, duration_s, actual_tps, refreshed_at)
        SELECT r.id, r.campaign_id, r.run_date, r.status,
               (SELECT count(*) FROM campaign.audience_members a WHERE a.campaign_run_id = r.id AND a.eligible),
               COALESCE(ms.messages, 0), COALESCE(ms.uniq, 0), COALESCE(ms.contacted, 0), COALESCE(ms.sent, 0), COALESCE(ms.dead, 0),
               COALESCE(ms.amb, 0), COALESCE(ms.sup, 0), COALESCE(ms.retried, 0),
               COALESCE((SELECT jsonb_object_agg(k, v) FROM (
                   SELECT key AS k, value AS v FROM jsonb_each((SELECT s.exclusion_breakdown -> 'totals'
                       FROM campaign.audience_snapshots s WHERE s.campaign_run_id = r.id))
                   WHERE key IN ('dnd','already_subscribed','cooldown','frequency_cap','rotation_consumed',
                                 'not_subscribed','lifecycle_not_matched')
                   UNION ALL
                   SELECT 'msg_' || lower(suppression_reason), to_jsonb(count(*)) FROM campaign.messages
                   WHERE campaign_run_id = r.id AND status = 'SUPPRESSED' GROUP BY suppression_reason) e), '{}'),
               COALESCE((SELECT jsonb_object_agg(k, jsonb_build_object('assigned', a, 'messages', n, 'sent', s,
                                                                       'contacted', u)) FROM (
                   SELECT COALESCE(av.k, mv.k) AS k, COALESCE(av.a, 0) AS a, COALESCE(mv.n, 0) AS n,
                          COALESCE(mv.s, 0) AS s, COALESCE(mv.u, 0) AS u
                   FROM (SELECT COALESCE(variant_key, '-') AS k, count(*) AS a FROM campaign.audience_members
                         WHERE campaign_run_id = r.id AND eligible GROUP BY 1) av
                   FULL JOIN (SELECT COALESCE(variant_key, '-') AS k, count(*) AS n,
                                     count(*) FILTER (WHERE status = 'SENT') AS s,
                                     count(DISTINCT customer_msisdn) FILTER (WHERE status = 'SENT') AS u
                              FROM campaign.messages WHERE campaign_run_id = r.id GROUP BY 1) mv ON mv.k = av.k) v), '{}'),
               COALESCE((SELECT jsonb_object_agg(k, jsonb_build_object('eligible', n, 'sent', s, 'contacted', u)) FROM (
                   SELECT COALESCE(a.zone, '-') AS k, count(DISTINCT a.customer_msisdn) AS n,
                          count(m.id) FILTER (WHERE m.status = 'SENT') AS s,
                          count(DISTINCT a.customer_msisdn) FILTER (WHERE m.status = 'SENT') AS u
                   FROM campaign.audience_members a
                   LEFT JOIN campaign.messages m ON m.campaign_run_id = a.campaign_run_id
                        AND m.customer_msisdn = a.customer_msisdn
                   WHERE a.campaign_run_id = r.id AND a.eligible GROUP BY 1) z), '{}'),
               COALESCE((SELECT jsonb_object_agg(k, jsonb_build_object('messages', n, 'sent', s)) FROM (
                   SELECT channel AS k, count(*) AS n, count(*) FILTER (WHERE status = 'SENT') AS s
                   FROM campaign.messages WHERE campaign_run_id = r.id GROUP BY 1) ch), '{}'),
               at.first_at, at.last_at,
               EXTRACT(epoch FROM at.last_at - at.first_at),
               CASE WHEN at.last_at > at.first_at THEN at.n / EXTRACT(epoch FROM at.last_at - at.first_at) END,
               now()
        FROM campaign.campaign_runs r
        LEFT JOIN LATERAL (
            SELECT count(*) AS messages, count(DISTINCT customer_msisdn) AS uniq,
                   count(DISTINCT customer_msisdn) FILTER (WHERE status = 'SENT') AS contacted,
                   count(*) FILTER (WHERE status = 'SENT') AS sent, count(*) FILTER (WHERE status = 'DEAD') AS dead,
                   count(*) FILTER (WHERE status = 'FAILED_UNCONFIRMED') AS amb,
                   count(*) FILTER (WHERE status = 'SUPPRESSED') AS sup,
                   count(*) FILTER (WHERE attempt_count > 1) AS retried
            FROM campaign.messages WHERE campaign_run_id = r.id) ms ON true
        LEFT JOIN LATERAL (
            SELECT min(attempted_at) AS first_at, max(attempted_at) AS last_at, count(*) AS n
            FROM campaign.message_attempts WHERE campaign_run_id = r.id) at ON true
        WHERE r.id = :rid
        ON CONFLICT (campaign_run_id) DO UPDATE SET
            status = EXCLUDED.status, eligible = EXCLUDED.eligible, messages = EXCLUDED.messages,
            unique_recipients = EXCLUDED.unique_recipients, contacted = EXCLUDED.contacted, sent = EXCLUDED.sent, dead = EXCLUDED.dead,
            ambiguous = EXCLUDED.ambiguous, suppressed = EXCLUDED.suppressed, retried = EXCLUDED.retried,
            exclusions = EXCLUDED.exclusions, by_variant = EXCLUDED.by_variant, by_zone = EXCLUDED.by_zone,
            by_channel = EXCLUDED.by_channel, first_attempt_at = EXCLUDED.first_attempt_at,
            last_attempt_at = EXCLUDED.last_attempt_at, duration_s = EXCLUDED.duration_s,
            actual_tps = EXCLUDED.actual_tps, refreshed_at = now()
    """), {"rid": rid})


JOBS = [("consent", job_consent), ("activations", job_activations), ("churn", job_churn),
        ("charges", job_charges), ("charges_late", job_charges_late), ("engagement", job_engagement),
        ("attribution", job_attribution), ("run_metrics", job_run_metrics)]
_REPEATABLE = {"activations", "churn", "charges", "engagement"}


def refresh(engine: Engine, *, budget_s: float = TIME_BUDGET_S) -> dict:
    """One refresh pass (skipped when another instance holds the lock)."""
    out: dict[str, int | str] = {}
    with engine.connect() as lock:
        if not lock.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}).scalar():
            lock.rollback()
            return {"skipped": "refresh in progress elsewhere"}
        lock.commit()
        try:
            deadline = time.monotonic() + budget_s
            for name, job in JOBS:
                n_total = 0
                while True:
                    try:
                        with engine.begin() as c:
                            c.execute(text("SET LOCAL statement_timeout = '60s'"))
                            res = job(c)
                    except Exception as exc:  # noqa: BLE001 - recorded; other jobs continue
                        _fail(engine, name if name != "engagement" else "engagement_chat", exc)
                        logger.warning("analytics_refresh.job_failed", job=name, error_type=type(exc).__name__)
                        metrics.incr("analytics:refresh_failures")
                        out[name] = "failed"
                        break
                    n, more = res if isinstance(res, tuple) else (res, res >= BATCH)
                    n_total += n
                    if name not in _REPEATABLE or not more or time.monotonic() > deadline:
                        out[name] = n_total
                        break
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
            lock.commit()
    return out
