"""Phase 2 §15 fault injection against the running STAGING stack.

Usage: python3 faults.py [scenario ...]        (default: all, in order)
       python3 faults.py --list

Each scenario creates a fresh SMS run (4 zones x QUOTA synthetic recipients),
starts it, waits until FRACTION of it is SENT, injects one fault, holds it,
restores, waits for the run to finish and then checks:

  - per-run gateway reconciliation (reconcile_run.py): every SENT message
    accepted exactly once, nothing accepted that the DB does not account for
    (FAILED_UNCONFIRMED is allowed to have reached the gateway),
  - no recipient accepted more than once,
  - the post-recovery 1-second peak at the gateway stays within the SMS cap
    (no catch-up burst),
  - scenario-specific expectations (e.g. nothing sent while Redis is down).

Staging only: every action goes through the pinned staging compose project or
the staging API. Results: fixtures/out/bench/faults/<scenario>.json (gitignored).
"""

from __future__ import annotations

import collections
import json
import subprocess
import sys
import time
from datetime import date

import reconcile_run
import sms_run
import stg

QUOTA = 5000          # per zone -> 20,000 messages per scenario
FRACTION = 0.25       # inject once this share is SENT
SMS_CAP = 140
OUT = sms_run.OUT / "faults"
SMS_WORKERS = [f"{stg.PROJECT}-worker-dispatch-sms-{i}" for i in (1, 2, 3)]


# ---------------------------------------------------------------- helpers --

def safe_scalar(sql: str):
    try:
        return stg.scalar(sql)
    except Exception:  # noqa: BLE001 - the database may be the thing that is down
        return None


def counts(rid: int) -> dict:
    rows = stg.psql(f"select status, count(*) from campaign.messages where campaign_run_id={rid} group by 1")
    return {k: int(v) for k, v in rows}


def run_status(rid: int) -> str | None:
    return safe_scalar(f"select status from campaign.campaign_runs where id={rid}")


def mock_total() -> int | None:
    try:
        _, s = stg.mock("GET", "/admin/stats")
        return int(s.get("last_id") or s["total"])
    except Exception:  # noqa: BLE001
        return None


def scenario(mode: str, **kw) -> None:
    s, _ = stg.mock("POST", "/admin/scenario", {"mode": mode, **kw})
    assert s == 200, s


def docker(*args: str) -> None:
    subprocess.run(["docker", *args], check=True, capture_output=True, timeout=300)


def create_run(name: str) -> int:
    base_id = int(stg.scalar(f"select id from campaign.bases where name='{sms_run.BENCH_BASE}'"))
    body = {"name": f"FAULT {name} {int(time.time())}", "channels": ["SMS"], "base_id": base_id,
            "zone_allocations": [{"zone_code": z, "allocation_value": QUOTA} for z in sms_run.ZONES],
            "zone_quota_mode": "ABSOLUTE", "product_exclusion_codes": ["AFYACALL_SUBSCRIBER"],
            "message_template": f"STAGING fault {name} - synthetic", "cooldown_days": 7}
    s, c = stg.api("POST", "/api/v1/campaigns", body)
    assert s in (200, 201), (s, c)
    stg.approve(c["id"])  # Phase 3: every run start needs an approved campaign
    s, run = stg.api("POST", "/api/v1/campaign-runs", {"campaign_id": c["id"], "run_date": date.today().isoformat()})
    assert s in (200, 201), (s, run)
    rid = run["id"]

    def ready():
        _, r = stg.api("GET", f"/api/v1/campaign-runs/{rid}")
        return r.get("status") in ("READY", "FAILED"), r
    r = stg.wait_for(ready, f"run {rid} audience", timeout=1800, every=2)
    assert r["status"] == "READY", r
    s, st = stg.api("POST", f"/api/v1/campaign-runs/{rid}/start")
    assert s in (200, 202), (s, st)
    return rid


# -------------------------------------------------------------- scenarios --
# Each returns (inject, restore, hold_seconds, notes). inject/restore get the
# run id; inject may return a dict of extra observations.

def sc_kill_dispatch_worker():
    """SIGKILL one of three SMS dispatch workers mid-run (crash, no cleanup)."""
    return (lambda rid: docker("kill", "-s", "KILL", SMS_WORKERS[0]),
            lambda rid: docker("start", SMS_WORKERS[0]), 20,
            "in-flight claims of the killed worker expire to FAILED_UNCONFIRMED; partitions rebalance")


def sc_stop_all_dispatch():
    """Graceful stop of every SMS dispatch worker (SIGTERM), then start."""
    return (lambda rid: stg.compose("stop", "worker-dispatch-sms"),
            lambda rid: stg.compose("start", "worker-dispatch-sms"), 45, "")


def sc_rebalance():
    """Scale SMS dispatch 3 -> 5 -> 3 mid-run (two consumer-group rebalances)."""
    def inject(rid):
        stg.compose("up", "-d", "--no-deps", "--scale", "worker-dispatch-sms=5", "worker-dispatch-sms")
    return (inject, lambda rid: stg.compose("up", "-d", "--no-deps", "--scale", "worker-dispatch-sms=3",
                                            "worker-dispatch-sms"), 40, "")


def sc_redis_outage():
    """Redis down 30 s: dispatch must fail closed (no gateway traffic)."""
    return (lambda rid: stg.compose("stop", "redis"), lambda rid: stg.compose("start", "redis"), 30,
            "expect ~0 gateway submissions while Redis is down")


def sc_postgres_outage():
    """PostgreSQL down 30 s."""
    return (lambda rid: stg.compose("stop", "postgres"), lambda rid: stg.compose("start", "postgres"), 30,
            "claims cannot be taken; outcomes that cannot be recorded resolve conservatively")


def sc_kafka_outage():
    """Kafka broker down 60 s."""
    return (lambda rid: stg.compose("stop", "kafka"), lambda rid: stg.compose("start", "kafka"), 60, "")


def sc_gateway_refused():
    """Gateway refuses connections for 30 s (nothing transmitted -> safe retry)."""
    return (lambda rid: scenario("connection_refused"), lambda rid: scenario("accept"), 30,
            "expect RETRYING then SENT, no FAILED_UNCONFIRMED")


def sc_gateway_outage():
    """Full gateway outage 30 s: new connections refused AND established keep-alive connections cut."""
    return (lambda rid: scenario("outage"), lambda rid: scenario("accept"), 30,
            "requests in flight at the cut become FAILED_UNCONFIRMED (never retried); everything else "
            "RETRYING then SENT")


def sc_gateway_503_retry_scheduler_down():
    """Gateway 503 for 2,000 submissions while the retry scheduler is stopped for 60 s."""
    def inject(rid):
        stg.compose("stop", "worker-retry-scheduler")
        scenario("http_503", count=2000)
    return (inject, lambda rid: stg.compose("start", "worker-retry-scheduler"), 60,
            "retries wait in RETRYING until the scheduler returns")


def sc_relay_down_with_retries():
    """Outbox relay stopped 60 s while 1,000 submissions get 503 (retries need the outbox)."""
    def inject(rid):
        stg.compose("stop", "worker-outbox-relay")
        scenario("http_503", count=1000)
    return (inject, lambda rid: stg.compose("start", "worker-outbox-relay"), 60, "")


def sc_message_events_down():
    """Message-events consumer stopped 60 s: dispatch must be unaffected."""
    return (lambda rid: stg.compose("stop", "worker-message-events"),
            lambda rid: stg.compose("start", "worker-message-events"), 60, "")


def sc_ambiguous_burst():
    """100 submissions accepted by the gateway but the response is lost."""
    return (lambda rid: scenario("accept_then_drop", count=100), lambda rid: scenario("accept"), 20,
            "exactly those become FAILED_UNCONFIRMED and are never retried")


def sc_full_restart():
    """Stop and start the whole staging stack mid-run."""
    def restore(rid):
        stg.compose("start")
        def up():
            try:
                return stg.api("GET", "/api/v1/ready")[0] == 200, None
            except Exception:  # noqa: BLE001 - still starting
                return False, None
        stg.wait_for(up, "api ready", timeout=600, every=3)
    return (lambda rid: stg.compose("stop", timeout=900), restore, 20, "")


def sc_kafka_volume_loss():
    """Kafka loses its volume (disposable staging data): topics, commands and offsets gone."""
    def inject(rid):
        stg.compose("stop", "kafka")
        stg.compose("rm", "-f", "kafka")
        docker("volume", "rm", f"{stg.PROJECT}_kafka_data")

    def restore(rid):
        stg.compose("up", "-d", "--no-deps", "kafka")
        stg.compose("up", "--no-deps", "kafka-init", timeout=600)
    return (inject, restore, 10,
            "lost dispatch commands are recovered by the stranded-QUEUED sweep (threshold 600 s)")


_SAVED: dict = {}


def sc_subscription_stale():
    """Projection becomes stale mid-run (sync stopped > max age): dispatch must stop."""
    def inject(rid):
        _SAVED["ts"] = stg.scalar("select max(last_success_at) from campaign.subscription_sync_status")
        stg.psql("update campaign.subscription_sync_status set last_success_at = now() - interval '49 hours'")

    def restore(rid):
        # the engine must have paused the run by itself before we heal it
        stg.wait_for(lambda: (run_status(rid) == "PAUSED", run_status(rid)), "auto-pause", timeout=300, every=2)
        stg.psql(f"update campaign.subscription_sync_status set last_success_at = '{_SAVED['ts']}'::timestamptz")
        s, _ = stg.api("POST", f"/api/v1/campaign-runs/{rid}/resume")
        assert s == 200, s
    return (inject, restore, 30, "run auto-pauses, resumes after the projection is fresh again")


SCENARIOS = collections.OrderedDict((n[3:], f) for n, f in globals().copy().items() if n.startswith("sc_"))


# ---------------------------------------------------------------- driver ---

def run_one(name: str) -> dict:
    inject, restore, hold, notes = SCENARIOS[name]()
    mock_before = mock_total()
    rid = create_run(name)
    # messages are created when the run starts; size the warm-up from the audience
    total = int(stg.scalar(f"select count(*) from campaign.audience_members where campaign_run_id={rid}"))
    assert total > 0, f"run {rid}: empty audience"
    stg.wait_for(lambda: (counts(rid).get("SENT", 0) >= FRACTION * total, None), "warm-up", timeout=1800)

    t_inject = time.time()
    m_inject = mock_total()
    inject(rid)
    samples = []
    end = time.time() + hold
    while time.time() < end:
        samples.append({"t": round(time.time() - t_inject, 1), "mock_total": mock_total(),
                        "run": run_status(rid)})
        time.sleep(5)
    m_before_restore = mock_total()
    t_restore = time.time()
    restore(rid)

    def finished():
        st = run_status(rid)
        return st in ("COMPLETED", "FAILED", "CANCELLED"), st
    final = stg.wait_for(finished, f"run {rid} completion", timeout=3600, every=10)
    t_done = time.time()

    sub = sms_run.mock_records_since(mock_before or 0, f"STAGING fault {name}")
    after = [sms_run.parse_ts(m) for m in sub if sms_run.parse_ts(m) > t_restore]
    attempts = stg.psql(f"select count(*) filter (where attempt_count > 1), coalesce(max(attempt_count),0) "
                        f"from campaign.messages where campaign_run_id={rid}")[0]
    rec = reconcile_run.reconcile(rid)
    peak_after = sms_run.per_second(after)["max_1s"] if after else 0
    res = {
        "scenario": name, "doc": SCENARIOS[name].__doc__, "expectation": notes, "run_id": rid,
        "messages": total, "hold_seconds": hold, "run_final": final,
        "recovery_seconds_after_restore": round(t_done - t_restore, 1),
        "gateway_submissions_during_fault": (m_before_restore - m_inject)
        if m_before_restore is not None and m_inject is not None else None,
        "samples": samples, "db_by_status": counts(rid),
        "messages_retried": int(attempts[0]), "max_attempt_count": int(attempts[1]),
        "post_restore_peak_1s": peak_after, "reconcile": rec,
    }
    res["PASS"] = bool(rec["RECONCILED"] and rec["recipients_accepted_more_than_once"] == 0
                       and final == "COMPLETED" and peak_after <= SMS_CAP + 1)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def main() -> None:
    if "--list" in sys.argv:
        for n, f in SCENARIOS.items():
            print(f"{n:38} {f.__doc__}")
        return
    names = [a for a in sys.argv[1:] if not a.startswith("-")] or list(SCENARIOS)
    for n in names:
        scenario("accept")
        r = run_one(n)
        short = {k: r[k] for k in ("scenario", "run_id", "run_final", "db_by_status", "messages_retried",
                                   "gateway_submissions_during_fault", "recovery_seconds_after_restore",
                                   "post_restore_peak_1s", "PASS")}
        short["reconciled"] = r["reconcile"]["RECONCILED"]
        print(json.dumps(short, default=str), flush=True)


if __name__ == "__main__":
    main()
