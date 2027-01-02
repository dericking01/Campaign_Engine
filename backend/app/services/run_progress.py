"""Live preparation progress of a campaign run (audience build, message
queueing, command publishing), for the run monitor.

The heavy steps run as single long SQL statements inside one transaction,
so nothing they write is visible to other sessions until they commit.
Workers therefore record each step in Redis as it starts and ends (key
``campaign:run_progress:<run id>``); the API combines that with what the
database can show at that moment (run status, active audience queries,
message counts).

Recording progress is best effort: a Redis error never affects the run.
"""

from __future__ import annotations

import json
import time

from sqlalchemy import text

from app.core.logging import get_logger
from app.redis.client import get_redis

logger = get_logger(component="run_progress")

KEY = "campaign:run_progress:{}"
TTL_SECONDS = 3 * 24 * 3600

# Display order and labels of every step, preparation through sending.
STEPS: list[tuple[str, str]] = [
    ("freshness", "Checking subscriber data is fresh"),
    ("breakdown", "Counting exclusions (DND, subscriptions, cooldown, frequency cap)"),
    ("select", "Selecting and reserving the audience"),
    ("snapshot", "Recording the audience snapshot"),
    ("waiting_start", "Ready, waiting to start"),
    ("materialize", "Creating messages"),
    ("eligibility", "Re-checking eligibility before sending"),
    ("subscriptions", "Recording subscription status"),
    ("sending", "Sending"),
]
LABELS = dict(STEPS)
ORDER = {k: i for i, (k, _) in enumerate(STEPS)}


def _load(r, run_id: int) -> dict:
    raw = r.get(KEY.format(run_id))
    return json.loads(raw) if raw else {"steps": {}}


def step(run_id: int, key: str, **detail) -> None:
    """Marks ``key`` as started now and ends every earlier open step."""
    try:
        r = get_redis()
        state = _load(r, run_id)
        now = time.time()
        for k, s in state["steps"].items():
            if s.get("ended_at") is None and ORDER.get(k, -1) < ORDER[key]:
                s["ended_at"] = now
        s = state["steps"].setdefault(key, {})
        s.update({"started_at": s.get("started_at") or now, "ended_at": None, **detail})
        state["updated_at"] = now
        r.set(KEY.format(run_id), json.dumps(state), ex=TTL_SECONDS)
    except Exception as exc:  # noqa: BLE001 - progress must never break a run
        logger.warning("run_progress.write_failed", campaign_run_id=run_id, error=type(exc).__name__)


def update(run_id: int, key: str, **detail) -> None:
    """Updates the detail of a started step (e.g. published count)."""
    try:
        r = get_redis()
        state = _load(r, run_id)
        state["steps"].setdefault(key, {"started_at": time.time(), "ended_at": None}).update(detail)
        state["updated_at"] = time.time()
        r.set(KEY.format(run_id), json.dumps(state), ex=TTL_SECONDS)
    except Exception as exc:  # noqa: BLE001
        logger.warning("run_progress.write_failed", campaign_run_id=run_id, error=type(exc).__name__)


def end(run_id: int, key: str, **detail) -> None:
    try:
        r = get_redis()
        state = _load(r, run_id)
        s = state["steps"].setdefault(key, {"started_at": time.time()})
        s.update({"ended_at": time.time(), **detail})
        state["updated_at"] = time.time()
        r.set(KEY.format(run_id), json.dumps(state), ex=TTL_SECONDS)
    except Exception as exc:  # noqa: BLE001
        logger.warning("run_progress.write_failed", campaign_run_id=run_id, error=type(exc).__name__)


# --- read side (API) -------------------------------------------------------

# pg_stat_activity shows only the first 1024 characters of a statement, so
# each heavy statement is recognised by how it starts.
_QUERY_STEPS = (
    ("SELECT count(*) AS base_members", "breakdown"),
    ("WITH cand AS", "select"),
    ("CREATE TEMP TABLE zone_candidates", "select"),
    ("WITH reserved AS", "select"),
    ("INSERT INTO campaign.audience_snapshots", "snapshot"),
    ("INSERT INTO campaign.messages", "materialize"),
    ("UPDATE campaign.messages m", "eligibility"),
    ("CREATE TEMP TABLE start_customers", "eligibility"),
    ("INSERT INTO start_suppressed", "eligibility"),
    ("WITH upd AS", "eligibility"),
    ("INSERT INTO campaign.contact_subscriptions", "subscriptions"),
)


APP_NAME = "campaign-run:{}"  # application_name of a run's audience zone transactions


def _active_run_query(db, run_id: int) -> dict | None:
    """The longest-running audience or queueing statement of this run in the
    database right now, if any. Zone transactions carry the run in
    application_name (several audience and scheduler workers work on runs
    at once); untagged statements still count."""
    rows = db.execute(text("""
        SELECT ltrim(query, E' \n\t') AS q, EXTRACT(EPOCH FROM now() - query_start) AS secs, wait_event_type
        FROM pg_stat_activity
        WHERE state = 'active' AND pid <> pg_backend_pid() AND datname = current_database()
          AND (application_name = :app OR application_name NOT LIKE 'campaign-run:%')
          AND (query LIKE '%campaign.base_members%' OR query LIKE '%campaign.rotation_members%'
               OR query LIKE '%campaign.audience_snapshots%' OR query LIKE '%campaign.messages%'
               OR query LIKE '%campaign.contact_subscriptions%' OR query LIKE '%start_customers%'
               OR query LIKE '%start_suppressed%')
        ORDER BY query_start
    """), {"app": APP_NAME.format(run_id)}).all()
    for r in rows:
        for prefix, key in _QUERY_STEPS:
            if r.q.startswith(prefix):
                return {"step": key, "seconds": round(float(r.secs), 1), "waiting_on": r.wait_event_type}
    return None


def _estimate_generation_seconds(db, base_members: int | None) -> dict | None:
    """Expected audience build time from earlier runs of at least 100k base
    members (seconds per member, median), scaled to this base."""
    if not base_members:
        return None
    rows = db.execute(text("""
        SELECT (exclusion_breakdown->>'generation_seconds')::float AS secs,
               (exclusion_breakdown->'totals'->>'base_members')::float AS members
        FROM campaign.audience_snapshots
        WHERE (exclusion_breakdown->'totals'->>'base_members')::float >= 100000
          AND exclusion_breakdown ? 'generation_seconds'
        ORDER BY generated_at DESC LIMIT 10
    """)).all()
    rates = sorted(r.secs / r.members for r in rows if r.members and r.secs)
    if not rates:
        return None
    rate = rates[len(rates) // 2]
    return {"seconds": round(rate * base_members), "based_on_runs": len(rates)}


def read(db, run_id: int) -> dict | None:
    run = db.execute(text("""
        SELECT r.id, r.status, r.status_reason, r.created_at, r.started_at, r.dispatch_published_at,
               r.campaign_id, c.base_id,
               (SELECT sum(member_count)::bigint FROM campaign.base_versions v WHERE v.is_current
                  AND (v.base_id = c.base_id OR v.base_id IN (SELECT base_id FROM campaign.campaign_zone_allocations
                                                              WHERE campaign_id = c.id))) AS base_members,
               (SELECT total_eligible FROM campaign.audience_snapshots s WHERE s.campaign_run_id = r.id) AS audience
        FROM campaign.campaign_runs r JOIN campaign.campaigns c ON c.id = r.campaign_id WHERE r.id = :id
    """), {"id": run_id}).mappings().first()
    if run is None:
        return None
    try:
        recorded = _load(get_redis(), run_id)["steps"]
    except Exception:  # noqa: BLE001
        recorded = {}

    status = run["status"]
    now = time.time()
    counts: dict[str, int] = {}
    if status not in ("PENDING", "AUDIENCE_GENERATING"):
        counts = {r.status: r.n for r in db.execute(text(
            "SELECT status, count(*) AS n FROM campaign.messages WHERE campaign_run_id = :id GROUP BY 1"),
            {"id": run_id})}
    total_msgs = sum(counts.values())
    sent_or_done = sum(v for k, v in counts.items() if k not in ("CREATED", "QUEUED", "SUBMITTING", "RETRYING"))

    live = _active_run_query(db, run_id) if status in ("AUDIENCE_GENERATING", "READY", "SCHEDULED") else None
    steps = []
    for key, label in STEPS:
        rec = recorded.get(key) or {}
        st = {"key": key, "label": label, "state": "pending", "seconds": None, "detail": {}}
        if rec.get("started_at"):
            end_at = rec.get("ended_at")
            st["state"] = "done" if end_at else "active"
            st["seconds"] = round((end_at or now) - rec["started_at"], 1)
            st["detail"] = {k: v for k, v in rec.items() if k not in ("started_at", "ended_at")}
        steps.append(st)
    by_key = {s["key"]: s for s in steps}

    def mark_done_before(key: str) -> None:
        # A later step is under way, so every earlier one has finished.
        for s in steps:
            if ORDER[s["key"]] < ORDER[key] and s["state"] != "done":
                s["state"] = "done"

    # Fill in what the database shows (also covers runs started before
    # progress was recorded, or a lost Redis key).
    if status == "AUDIENCE_GENERATING":
        if live and not any(s["state"] == "active" for s in steps):
            mark_done_before(live["step"])
            by_key[live["step"]].update(state="active", seconds=live["seconds"])
        elif not live and not any(s["state"] == "active" for s in steps):
            by_key["breakdown"]["state"] = "active"
    elif status in ("READY", "SCHEDULED"):
        if live and live["step"] in ("materialize", "eligibility", "subscriptions") \
                and not any(s["state"] == "active" and ORDER[s["key"]] > ORDER["waiting_start"] for s in steps):
            # Queueing has started (the scheduler worker holds one transaction until RUNNING).
            mark_done_before(live["step"])
            for s in steps:
                if s["state"] == "active" and ORDER[s["key"]] < ORDER[live["step"]]:
                    s["state"] = "done"
            by_key[live["step"]].update(state="active", seconds=live["seconds"])
        else:
            mark_done_before("waiting_start")
            if by_key["waiting_start"]["state"] == "pending":
                by_key["waiting_start"]["state"] = "active"
    elif status in ("RUNNING", "PAUSED", "COMPLETED", "CANCELLED"):
        mark_done_before("sending")
        by_key["sending"]["state"] = "active" if status in ("RUNNING", "PAUSED") else "done"
        by_key["sending"]["detail"] = {**by_key["sending"]["detail"], "done": sent_or_done, "total": total_msgs,
                                       "by_status": counts}

    if total_msgs:
        by_key["sending"]["pct"] = round(100 * sent_or_done / total_msgs, 1)

    active = next((s for s in steps if s["state"] == "active"), None)
    building_secs = None
    if status in ("PENDING", "AUDIENCE_GENERATING"):
        building_secs = round(now - run["created_at"].timestamp(), 1)
    return {
        "run_id": run_id,
        "status": status,
        "status_reason": run["status_reason"],
        "base_members": run["base_members"],
        "audience": run["audience"],
        "messages": total_msgs,
        "active_step": active["key"] if active else None,
        "steps": steps,
        "live_query": live,
        "audience_build_seconds": building_secs,
        "audience_build_estimate": _estimate_generation_seconds(db, run["base_members"])
        if status in ("PENDING", "AUDIENCE_GENERATING") else None,
        "recorded": bool(recorded),
        "dispatch": _dispatch_view(db, run, counts, recorded, live, now),
        "updated_at": now,
    }


def _sending_blocked_reason(db) -> str | None:
    from app.services import campaign_hours
    from app.services.settings_service import get_setting

    try:
        if not bool(get_setting(db, "dispatch_enabled", False)):
            return "Sending is switched off (dispatch kill switch)."
    except Exception:  # noqa: BLE001
        return "The dispatch switch cannot be read."
    if not campaign_hours.is_open(db):
        return campaign_hours.CLOSED_REASON
    return None


def _dispatch_view(db, run, counts: dict, recorded: dict, live, now: float) -> dict:
    """Where the run stands and why, with its share of the channel and its
    actual sending rate (fair dispatch: app.services.dispatch_feed)."""
    from app.services import dispatch_feed, run_rates

    status = run["status"]
    queued = counts.get("QUEUED", 0) + counts.get("RETRYING", 0)
    view: dict = {"state": status.lower(), "reason": None, "tps": None, "share_tps": None, "capacity_tps": None,
                  "runs_sharing": None, "outstanding": None, "remaining": queued, "eta_seconds": None,
                  "waiting_seconds": None}
    waiting = recorded.get("waiting_start") or {}
    if status in ("PENDING", "AUDIENCE_GENERATING"):
        view["state"] = "preparing"
    elif status in ("READY", "SCHEDULED"):
        requested = waiting.get("start_requested_at")
        init_started = (recorded.get("materialize") or {}).get("started_at")
        if live or (init_started and init_started >= (requested or 0)):
            view["state"] = "initialising"
        elif requested:
            view.update(state="waiting_worker", waiting_seconds=round(now - requested, 1),
                        reason="Start requested; waiting for a free scheduler worker.")
        else:
            view.update(state="waiting_schedule", reason=run["status_reason"])
    elif status == "PAUSED":
        view["reason"] = run["status_reason"] or "Paused."
    elif status == "RUNNING":
        view["state"] = "dispatching"
        view["tps"] = run_rates.run_tps(run["id"])
        st = dispatch_feed.read_state()
        mine = None
        if st:
            for ch in st.get("channels", {}).values():
                r = ch.get("runs", {}).get(str(run["id"]))
                if r is not None:
                    mine = (ch, r)
                    break
        if mine:
            ch, r = mine
            view.update(share_tps=ch.get("share_tps"), capacity_tps=ch.get("capacity_tps"),
                        runs_sharing=ch.get("runs_sharing"), outstanding=r.get("outstanding"))
        blocked = _sending_blocked_reason(db)
        if blocked:
            view.update(state="blocked", reason=blocked)
        elif st is None or now - float(st.get("ts", 0)) > 20:
            view.update(state="blocked", reason="The dispatch feeder is not running; nothing new is released.")
        elif queued and not (view["tps"] or 0) and (recorded.get("sending") or {}).get("started_at", now) < now - 60:
            view["reason"] = "Messages are queued but none were sent in the last 30 s."
        rate = view["tps"] or 0
        if queued and rate > 0.5:
            view["eta_seconds"] = round(queued / rate)
        elif queued and view["share_tps"]:
            view["eta_seconds"] = round(queued / view["share_tps"])
    return view
