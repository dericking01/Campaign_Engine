"""Minimal operational alerts (Phase 4) through the EXISTING AfyaCall
monitoring: the OpenTelemetry collector the other AfyaCall services
already export to (OTLP/HTTP JSON logs, ALERT_OTLP_LOGS_URL). No second
monitoring platform, no new SDK.

Evaluated by worker-rotation every ALERT_EVALUATE_SECONDS under an
advisory lock. Each condition has a stable key; campaign.alerts keeps at
most one OPEN row per key (partial unique index), so:

* dedup      a condition that stays true updates last_seen_at only
* no flood   re-notification at most every ALERT_RENOTIFY_MINUTES
* recovery   when the condition clears the row is resolved and one
             recovery notification is sent
* persistent conditions (Kafka lag, outbox backlog) must hold for
             PERSIST_S before they fire (pending state in Redis)

Alerts are also listed in the portal (dashboard + /alerts).
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(component="alerts")
settings = get_settings()

LOCK_KEY = 0x0CA3_A1E7
EXPECTED_WORKERS = ("ingestion", "outbox-relay", "audience", "scheduler", "dispatch-sms", "retry-scheduler",
                    "message-events", "analytics", "rotation")
STALL_S = 300
KAFKA_LAG_THRESHOLD = 50_000
OUTBOX_BACKLOG_AGE_S = 300
PERSIST_S = 300
FAILURE_RATE_MIN_ATTEMPTS = 200
FAILURE_RATE_THRESHOLD = 0.20
GATEWAY_MIN_ATTEMPTS = 20
DB_SIZE_WARN_GB = 200.0
AMBIGUOUS_RATE_THRESHOLD = 0.02
# attempted_at is written when the gateway answers: a request started just
# before 18:30 may be recorded shortly after it.
OUTSIDE_HOURS_GRACE_S = 60
# Immediate (no persistence): critical safety violations.
SAFETY_KEYS = ("tps_ceiling_violation", "dispatch_outside_campaign_hours", "frequency_cap_violation")
ANALYTICS_FAILURES = 3
ANALYTICS_STALE_S = 1800


def _campaign_intelligence_conditions(db: Session, out: dict) -> None:
    """Frequency cap, scheduled execution, variant assignment and analytics
    integrity. All bounded to recent rows."""
    from app.services import frequency_service as freq
    from app.services.campaign_hours import TZ

    # Hard cap: customers contacted in the last 15 min whose active weight in
    # the rolling window exceeds the cap (should be impossible).
    n = db.execute(text(f"""
        SELECT count(*) FROM (
            SELECT f.customer_msisdn FROM campaign.contact_frequency f
            WHERE f.customer_msisdn IN (SELECT customer_msisdn FROM campaign.contact_frequency
                                        WHERE source = 'ENGINE' AND contacted_at > now() - interval '15 minutes')
              AND {freq.active('f')}
            GROUP BY 1 HAVING sum(f.weight) > :cap) x"""), {"cap": freq.FREQUENCY_CAP}).scalar()
    if n:
        out["frequency_cap_violation"] = ("CRITICAL", f"{n} customers above the frequency cap of "
                                          f"{freq.FREQUENCY_CAP} campaign messages per 7 days", {"customers": int(n)})

    # Scheduled executions that did not happen today.
    today = datetime.now(TZ).date()
    for r in db.execute(text("""
        SELECT e.schedule_id, c.name, e.action, e.detail FROM campaign.schedule_executions e
        JOIN campaign.campaigns c ON c.id = e.campaign_id
        WHERE e.planned_date = :d AND (e.action = 'SKIPPED_MISSED'
              OR (e.action IN ('START_DEFERRED','DEFERRED_STALE_PROJECTION','RESUME_DEFERRED')
                  AND e.created_at < now() - interval '15 minutes'
                  AND NOT EXISTS (SELECT 1 FROM campaign.schedule_executions s2 WHERE s2.schedule_id = e.schedule_id
                                  AND s2.planned_date = e.planned_date AND s2.action IN ('STARTED','RUN_CREATED',
                                  'CARRYOVER_RESUMED') AND s2.created_at > e.created_at)))"""), {"d": today}):
        out[f"scheduled_execution_missed:{r.schedule_id}"] = (
            "WARNING", f"Scheduled campaign {r.name} did not execute today ({r.action}: {(r.detail or '')[:120]})",
            {"schedule_id": r.schedule_id, "action": r.action})

    # Variant assignment: every customer message of a variant run carries the
    # variant its audience member was assigned.
    for r in db.execute(text("""
        SELECT m.campaign_run_id, count(*) AS n FROM campaign.campaign_runs r
        JOIN campaign.messages m ON m.campaign_run_id = r.id
        JOIN campaign.audience_members am ON am.campaign_run_id = m.campaign_run_id
             AND am.customer_msisdn = m.customer_msisdn
        WHERE r.started_at > now() - interval '2 days' AND am.variant_key IS NOT NULL
          AND m.variant_key IS DISTINCT FROM am.variant_key
        GROUP BY 1""")):
        out[f"variant_assignment_mismatch:{r.campaign_run_id}"] = (
            "CRITICAL", f"Run {r.campaign_run_id}: {r.n} messages carry a variant other than the customer's "
            "assignment", {"run_id": r.campaign_run_id, "messages": int(r.n)})

    # Analytics refresh failing persistently.
    for r in db.execute(text("""
        SELECT source, consecutive_failures, last_error, last_success_at FROM campaign.analytics_watermarks
        WHERE consecutive_failures >= :f
           OR (last_success_at IS NOT NULL AND last_success_at < now() - make_interval(secs => :s))"""),
            {"f": ANALYTICS_FAILURES, "s": ANALYTICS_STALE_S}):
        out[f"analytics_refresh_failing:{r.source}"] = (
            "WARNING", f"Analytics source {r.source} not refreshed ({r.consecutive_failures} consecutive failures"
            f"{': ' + r.last_error[:120] if r.last_error else ''})", {"source": r.source})

    # Attribution integrity: credited touches must precede the event within
    # the window and every credited charge must exist in the projection.
    bad = db.execute(text("""
        SELECT count(*) FROM campaign.attributed_outcomes ao
        WHERE ao.attributed_at > now() - interval '1 day'
          AND (ao.contacted_at > ao.event_at OR ao.event_at > ao.contacted_at + make_interval(days => ao.window_days)
               OR (ao.outcome_type = 'CHARGE' AND NOT EXISTS (SELECT 1 FROM campaign.src_charges s
                                                               WHERE s.source_id = ao.source_id))
               OR (ao.outcome_type = 'ACTIVATION' AND NOT EXISTS (SELECT 1 FROM campaign.src_activations s
                                                                   WHERE s.source_id = ao.source_id)))""")).scalar()
    if bad:
        out["attribution_inconsistency"] = ("WARNING", f"{bad} attributed outcomes fail integrity checks "
                                            "(touch after event, outside window, or missing source event)",
                                            {"rows": int(bad)})


def _conditions(db: Session) -> dict[str, tuple[str, str, dict]]:
    """key -> (severity, summary, detail) for every condition true now."""
    from app.observability import metrics
    from app.observability.snapshot import HEARTBEAT_STALE_S, workers
    from app.services.settings_service import get_setting

    from app.services import campaign_hours

    out: dict[str, tuple[str, str, dict]] = {}
    dispatch_on = bool(get_setting(db, "dispatch_enabled", False))
    hours_open = campaign_hours.is_open(db)
    dispatching = dispatch_on and hours_open  # otherwise idle/held queues are expected

    # Workers (heartbeats in Redis). Redis unreachable is itself an alert.
    try:
        seen: dict[str, bool] = {}
        for w in workers():
            seen[w["worker_type"]] = seen.get(w["worker_type"], False) or w["healthy"]
        for wt in EXPECTED_WORKERS:
            if not seen.get(wt):
                out[f"worker_unavailable:{wt}"] = ("CRITICAL", f"Worker {wt} unavailable (no heartbeat within "
                                                   f"{HEARTBEAT_STALE_S}s)", {"worker_type": wt})
        gauges = metrics.read_all()["gauges"]
    except Exception as exc:  # noqa: BLE001
        out["dependency_unavailable:redis"] = ("CRITICAL", "Redis unreachable - dispatch fails closed",
                                               {"error": type(exc).__name__})
        gauges = {}

    # Stalled campaigns: RUNNING with pending messages but no attempt for STALL_S.
    if dispatching:
        for r in db.execute(text("""
            SELECT r.id, c.name FROM campaign.campaign_runs r JOIN campaign.campaigns c ON c.id = r.campaign_id
            WHERE r.status = 'RUNNING' AND r.started_at < now() - make_interval(secs => :s)
              AND EXISTS (SELECT 1 FROM campaign.messages m WHERE m.campaign_run_id = r.id
                          AND m.status IN ('QUEUED','SUBMITTING') )
              AND NOT EXISTS (SELECT 1 FROM campaign.message_attempts a WHERE a.campaign_run_id = r.id
                              AND a.attempted_at > now() - make_interval(secs => :s))
        """), {"s": STALL_S}):
            out[f"campaign_stalled:{r.id}"] = ("CRITICAL", f"Run {r.id} ({r.name}) running but no submission for "
                                               f"{STALL_S // 60} min", {"run_id": r.id})

    # Projection freshness of products in use.
    from app.services.eligibility_service import projection_freshness
    from app.services.subscription_service import products_in_use

    for code, why in projection_freshness(db, products_in_use(db)).items():
        out[f"projection_stale:{code}"] = ("CRITICAL", f"Subscriber projection {code} stale ({why}) - dispatch "
                                           "and generation are blocked", {"product_code": code})

    # Gateway: recent attempts all failing / failure rate abnormal.
    g = db.execute(text("""
        SELECT count(*) AS n, count(*) FILTER (WHERE outcome = 'SENT') AS ok,
               count(*) FILTER (WHERE outcome IN ('FAILED','AMBIGUOUS')) AS bad
        FROM campaign.message_attempts WHERE attempted_at > now() - interval '5 minutes'
    """)).mappings().one()
    if g["n"] >= GATEWAY_MIN_ATTEMPTS and g["ok"] == 0:
        out["gateway_unavailable"] = ("CRITICAL", f"Gateway rejecting/unreachable: 0 of {g['n']} submissions "
                                      "accepted in 5 min", dict(g))
    f = db.execute(text("""
        SELECT count(*) AS n, count(*) FILTER (WHERE outcome IN ('FAILED','AMBIGUOUS')) AS bad
        FROM campaign.message_attempts WHERE attempted_at > now() - interval '15 minutes'
    """)).mappings().one()
    if f["n"] >= FAILURE_RATE_MIN_ATTEMPTS and f["bad"] / f["n"] > FAILURE_RATE_THRESHOLD:
        out["failure_rate_abnormal"] = ("WARNING", f"Abnormal failure rate {100 * f['bad'] / f['n']:.1f}% of "
                                        f"{f['n']} submissions in 15 min", dict(f))
    a = db.execute(text("""
        SELECT count(*) AS n, count(*) FILTER (WHERE outcome = 'AMBIGUOUS') AS ambiguous
        FROM campaign.message_attempts WHERE attempted_at > now() - interval '15 minutes'
    """)).mappings().one()
    if a["n"] >= FAILURE_RATE_MIN_ATTEMPTS and a["ambiguous"] / a["n"] > AMBIGUOUS_RATE_THRESHOLD:
        out["ambiguous_rate_abnormal"] = ("CRITICAL", f"Ambiguous (unconfirmed) submissions {a['ambiguous']} of "
                                          f"{a['n']} in 15 min - held for reconciliation, never auto-retried",
                                          dict(a))

    # Safety: configured TPS ceilings (global and per channel) over the last 3 minutes.
    caps = {r.channel: int(r.tps_allocation) for r in db.execute(text(
        "SELECT channel, tps_allocation FROM campaign.channel_configs"))}
    peaks = db.execute(text("""
        SELECT m.channel, date_trunc('second', a.attempted_at) AS s, count(*) AS n
        FROM campaign.message_attempts a JOIN campaign.messages m ON m.id = a.message_id
        WHERE a.attempted_at > now() - interval '3 minutes' GROUP BY 1, 2
    """)).all()
    per_sec: dict = {}
    worst: dict[str, int] = {}
    for p in peaks:
        per_sec[p.s] = per_sec.get(p.s, 0) + p.n
        worst[p.channel] = max(worst.get(p.channel, 0), p.n)
    over = {ch: n for ch, n in worst.items() if ch in caps and n > caps[ch]}
    gmax = max(per_sec.values(), default=0)
    if gmax > settings.global_tps_limit:
        over["GLOBAL"] = gmax
    if over:
        out["tps_ceiling_violation"] = ("CRITICAL", f"TPS ceiling exceeded (peak per second {over}; ceilings "
                                        f"global {settings.global_tps_limit}, {caps})", {"peaks": over})

    # Safety: gateway submissions outside the mandatory campaign hours.
    oh = db.execute(text("""
        SELECT count(*) FROM campaign.message_attempts
        WHERE attempted_at > now() - interval '15 minutes'
          AND NOT ((attempted_at AT TIME ZONE 'Africa/Dar_es_Salaam')::time >= time '08:00'
                   AND (attempted_at AT TIME ZONE 'Africa/Dar_es_Salaam')::time
                       < time '18:30' + make_interval(secs => :g))
    """), {"g": OUTSIDE_HOURS_GRACE_S}).scalar()
    if oh:
        out["dispatch_outside_campaign_hours"] = ("CRITICAL", f"{oh} gateway submissions outside the permitted "
                                                  "campaign hours 08:00-18:30 EAT in the last 15 min",
                                                  {"submissions": int(oh)})

    # Persistent Kafka lag / outbox backlog (gauges written by the workers).
    for name, gv in gauges.items():
        if name.startswith("kafka:lag:") and "dispatch" in name and not dispatching:
            continue  # commands are held in Kafka by design (kill switch / outside campaign hours)
        if name.startswith("kafka:lag:") and gv["age_s"] < 300 and gv["value"] > KAFKA_LAG_THRESHOLD:
            out[f"kafka_lag:{name[10:]}"] = ("WARNING", f"Kafka lag {name[10:]} = {int(gv['value'])}",
                                             {"lag": gv["value"], "_persist": True})
        if name.startswith("kafka:watchdog:") and name.endswith(":stuck") and gv["age_s"] < 600 and gv["value"]:
            wt = name.split(":")[2]
            out[f"kafka_consumer_stuck:{wt}"] = ("CRITICAL", f"Kafka consumer {wt} stuck (watchdog)", {})
    ob = db.execute(text("SELECT EXTRACT(EPOCH FROM now() - min(created_at)) FROM campaign.events "
                         "WHERE published_at IS NULL")).scalar()
    if ob and float(ob) > OUTBOX_BACKLOG_AGE_S:
        out["outbox_backlog"] = ("WARNING", f"Outbox backlog: oldest unpublished event {int(float(ob))}s old",
                                 {"oldest_s": float(ob), "_persist": True})

    # Storage pressure of the campaign schema (the database itself is shared
    # with every AfyaCall domain, so its total size is not ours to alert on).
    size_gb = db.execute(text("""SELECT COALESCE(sum(pg_total_relation_size(c.oid)), 0) / 1e9
                                 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                                 WHERE n.nspname = 'campaign' AND c.relkind IN ('r', 'm')""")).scalar()
    if size_gb and float(size_gb) > DB_SIZE_WARN_GB:
        out["db_storage"] = ("WARNING", f"Campaign schema {float(size_gb):.0f} GB above {DB_SIZE_WARN_GB:.0f} GB",
                             {"size_gb": float(size_gb)})
    try:
        _campaign_intelligence_conditions(db, out)
    except Exception as exc:  # noqa: BLE001 - never blocks the core alerts
        db.rollback()
        logger.warning("alerts.intelligence_conditions_failed", error=type(exc).__name__)
    return out


def _persisted(key: str, active: bool) -> bool:
    """True once a persistent condition has held for PERSIST_S."""
    from app.redis.client import get_redis

    try:
        r = get_redis()
        rk = f"alerts:pending:{key}"
        if not active:
            r.delete(rk)
            return False
        r.set(rk, int(time.time()), nx=True)
        r.expire(rk, PERSIST_S * 4)  # refreshed while the condition holds
        since = int(r.get(rk) or time.time())
        return time.time() - since >= PERSIST_S
    except Exception:  # noqa: BLE001
        return active


def notify(key: str, severity: str, summary: str, state: str, detail: dict | None = None) -> bool:
    """One OTLP/HTTP JSON log record to the existing collector."""
    url = settings.alert_otlp_logs_url
    if not url:
        return False
    sev = {"CRITICAL": (17, "ERROR"), "WARNING": (13, "WARN")}.get(severity, (9, "INFO"))
    if state == "resolved":
        sev = (9, "INFO")

    def attr(k, v):
        return {"key": k, "value": {"stringValue": str(v)}}

    body = {"resourceLogs": [{
        "resource": {"attributes": [attr("service.name", "afyacall-campaign-engine"),
                                    attr("deployment.environment", settings.environment)]},
        "scopeLogs": [{"scope": {"name": "campaign-engine.alerts"}, "logRecords": [{
            "timeUnixNano": str(time.time_ns()), "severityNumber": sev[0], "severityText": sev[1],
            "body": {"stringValue": f"[{state.upper()}] {summary}"},
            "attributes": [attr("alert.key", key), attr("alert.state", state), attr("alert.severity", severity),
                           attr("alert.detail", json.dumps(detail or {}, default=str)[:1000])],
        }]}],
    }]}
    try:
        resp = httpx.post(url, json=body, timeout=5.0)
        return resp.status_code < 300
    except Exception as exc:  # noqa: BLE001 - retried at the next evaluation
        logger.warning("alerts.notify_failed", key=key, error=type(exc).__name__)
        return False


def evaluate(db: Session) -> dict:
    now = datetime.now(timezone.utc)
    current = _conditions(db)
    persistent_keys = {k for k, v in current.items() if v[2].get("_persist")}
    for k in list(persistent_keys):
        if not _persisted(k, True):
            current.pop(k)
    try:  # clear pending state of persistent conditions that no longer hold
        from app.redis.client import get_redis

        r = get_redis()
        for rk in r.scan_iter("alerts:pending:*", count=200):
            if rk.decode()[15:] not in persistent_keys:
                r.delete(rk)
    except Exception:  # noqa: BLE001
        pass

    open_rows = {r.alert_key: r for r in db.execute(text(
        "SELECT id, alert_key, severity, summary, notified_at FROM campaign.alerts WHERE resolved_at IS NULL"))}
    fired = resolved = renotified = 0
    for key, (sev, summary, detail) in current.items():
        detail = {k: v for k, v in detail.items() if not k.startswith("_")}
        row = open_rows.get(key)
        if row is None:
            ok = notify(key, sev, summary, "firing", detail)
            db.execute(text("""
                INSERT INTO campaign.alerts (alert_key, severity, summary, detail, notified_at)
                VALUES (:k, :s, :m, CAST(:d AS jsonb), CASE WHEN :ok THEN now() END)
                ON CONFLICT (alert_key) WHERE resolved_at IS NULL DO UPDATE SET last_seen_at = now()
            """), {"k": key, "s": sev, "m": summary, "d": json.dumps(detail, default=str), "ok": ok})
            logger.error("alert.firing", key=key, severity=sev, summary=summary)
            fired += 1
        else:
            due = row.notified_at is None or (now - row.notified_at).total_seconds() > \
                settings.alert_renotify_minutes * 60
            ok = notify(key, sev, summary, "firing", detail) if due else False
            db.execute(text("""UPDATE campaign.alerts SET last_seen_at = now(), summary = :m, severity = :s,
                               detail = CAST(:d AS jsonb), notified_at = CASE WHEN :ok THEN now() ELSE notified_at END
                               WHERE id = :id"""),
                       {"id": row.id, "m": summary, "s": sev, "d": json.dumps(detail, default=str), "ok": ok})
            renotified += int(ok)
    for key, row in open_rows.items():
        if key in current:
            continue
        ok = notify(key, row.severity, f"Recovered: {row.summary}", "resolved")
        db.execute(text("UPDATE campaign.alerts SET resolved_at = now(), "
                        "recovery_notified_at = CASE WHEN :ok THEN now() END WHERE id = :id"),
                   {"id": row.id, "ok": ok})
        logger.info("alert.resolved", key=key)
        resolved += 1
    db.commit()
    return {"open": len(current), "fired": fired, "resolved": resolved, "renotified": renotified}


def run_evaluation(engine) -> dict:
    from sqlalchemy.orm import Session as _S

    with engine.connect() as conn:
        if not conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}).scalar():
            conn.rollback()
            return {"skipped": "another evaluation in progress"}
        conn.commit()
        try:
            with _S(bind=engine) as db:
                return evaluate(db)
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
            conn.commit()
