"""Phase 2 staging bench: one SMS run on the 17M base, measured end to end.

Usage: python3 sms_run.py <per_zone_quota> <label> [--channels SMS,IVR,DOCTOR]

Creates a campaign (ABSOLUTE quota per dataset zone, subscriber exclusion,
7-day cooldown), generates the audience (timed = benchmark A), starts the
run, waits for it to finish, then measures actual gateway TPS from the mock's
own receive timestamps and reconciles DB message states against mock
submissions. Writes a JSON result under fixtures/out/bench/ (gitignored).
Prints counts only; never MSISDNs.
"""

from __future__ import annotations

import collections
import json
import sys
import time
from datetime import date, datetime

import stg

BENCH_BASE = "BENCH National 17M"
ZONES = ["CENTRAL", "LAKE", "NORTHERN", "SOUTH"]
OUT = stg.ROOT / "deploy/staging/fixtures/out/bench"


def max_sliding(ts_list: list[float], window: float = 1.0) -> int:
    """Most arrivals inside any `window`-second interval (stricter than
    calendar-second buckets, which can split a burst in two)."""
    ts = sorted(ts_list)
    best = j = 0
    for i, t in enumerate(ts):
        while ts[j] <= t - window:
            j += 1
        best = max(best, i - j + 1)
    return best


def per_second(ts_list: list[float]) -> dict:
    if not ts_list:
        return {}
    buckets = collections.Counter(int(t) for t in ts_list)
    secs = range(min(buckets), max(buckets) + 1)
    series = [buckets.get(s, 0) for s in secs]
    steady = series[2:-2] if len(series) > 6 else series  # drop ramp-up/tail seconds
    return {
        "first_to_last_s": round(max(ts_list) - min(ts_list), 2),
        "seconds": len(series),
        "avg_tps": round(len(ts_list) / max(1, len(series)), 2),
        "steady_avg_tps": round(sum(steady) / max(1, len(steady)), 2),
        "max_1s": max(series),
        "max_sliding_1s": max_sliding(ts_list),
        "min_1s_steady": min(steady) if steady else 0,
    }


def parse_ts(m: dict) -> float:
    """Gateway arrival time: recv_ms (before the mock's simulated latency)
    when recorded, else the response timestamp."""
    if m.get("recv_ms"):
        return m["recv_ms"] / 1000.0
    if m.get("ts_ms"):
        return m["ts_ms"] / 1000.0
    return datetime.strptime(m["ts"], "%Y-%m-%dT%H:%M:%S%z").timestamp()


_EXTRACT = r"""
import hashlib, json, sys
after, prefix = int(sys.argv[1]), sys.argv[2]
for line in open("/data/submissions.jsonl"):
    try:
        m = json.loads(line)
    except ValueError:
        continue
    if m["id"] > after and (m.get("text") or "").startswith(prefix):
        print(json.dumps({"id": m["id"], "port": m.get("port"), "ts": m.get("ts"), "ts_ms": m.get("ts_ms"),
                          "recv_ms": m.get("recv_ms"),
                          "channel_tag": (m["text"][len(prefix):].split() or [""])[0],
                          "accepted": m.get("accepted"),
                          "to": hashlib.sha256(m["to"].encode()).hexdigest()[:16]}))
"""


def mock_records_since(after_id: int, prefix: str) -> list[dict]:
    """Every mock submission after after_id, read from the mock's full JSONL
    record (the admin API only keeps a recent ring). Recipients are hashed
    inside the container, so no MSISDN reaches this process."""
    out = stg.subprocess.run(
        ["docker", "exec", f"{stg.PROJECT}-mock-kannel-1", "python3", "-c", _EXTRACT, str(after_id), prefix],
        capture_output=True, text=True, timeout=1800, check=True)
    rows = [json.loads(ln) for ln in out.stdout.splitlines() if ln]
    return rows


def main() -> None:
    quota = int(sys.argv[1])
    label = sys.argv[2]
    channels = ["SMS"]
    if "--channels" in sys.argv:
        channels = sys.argv[sys.argv.index("--channels") + 1].split(",")
    base_id = int(stg.psql(f"select id from campaign.bases where name='{BENCH_BASE}'")[0][0])
    s, mstats0 = stg.mock("GET", "/admin/stats")
    mock_before = mstats0.get("last_id") or mstats0["total"]

    body = {"name": f"BENCH {label} {int(time.time())}", "channels": channels, "base_id": base_id,
            "zone_allocations": [{"zone_code": z, "allocation_value": quota} for z in ZONES],
            "zone_quota_mode": "ABSOLUTE", "product_exclusion_codes": ["AFYACALL_SUBSCRIBER"],
            "message_template": "STAGING bench message - synthetic", "cooldown_days": 7}
    s, c = stg.api("POST", "/api/v1/campaigns", body)
    assert s in (200, 201), (s, c)
    stg.approve(c["id"])  # Phase 3: every run start needs an approved campaign
    t0 = time.time()
    s, run = stg.api("POST", "/api/v1/campaign-runs", {"campaign_id": c["id"], "run_date": date.today().isoformat()})
    assert s in (200, 201), (s, run)
    rid = run["id"]

    def ready():
        _, r = stg.api("GET", f"/api/v1/campaign-runs/{rid}")
        return r.get("status") in ("READY", "FAILED", "COMPLETED", "RUNNING"), r
    r = stg.wait_for(ready, f"run {rid} audience", timeout=7200, every=2)
    t_audience = time.time() - t0
    assert r["status"] != "FAILED", r
    n_aud = int(stg.psql(f"select count(*) from campaign.audience_members where campaign_run_id={rid}")[0][0])
    print(f"run {rid}: audience {n_aud} in {t_audience:.1f}s", flush=True)

    t1 = time.time()
    s, st = stg.api("POST", f"/api/v1/campaign-runs/{rid}/start")
    assert s in (200, 202), (s, st)

    def done():
        _, r2 = stg.api("GET", f"/api/v1/campaign-runs/{rid}")
        return r2.get("status") in ("COMPLETED", "FAILED", "CANCELLED"), r2
    r2 = stg.wait_for(done, f"run {rid} dispatch", timeout=6 * 3600, every=5)
    t_dispatch = time.time() - t1

    by_status = dict(stg.psql(
        f"select status, count(*) from campaign.messages where campaign_run_id={rid} group by 1"))
    by_status = {k: int(v) for k, v in by_status.items()}
    sub = mock_records_since(mock_before, "STAGING bench message")
    ts = [parse_ts(m) for m in sub]
    by_port = collections.defaultdict(list)
    for m, t in zip(sub, ts):
        by_port[m.get("port")].append(t)
    accepted_recipients = collections.Counter(m["to"] for m in sub if m.get("accepted"))
    dup_recipients = sum(1 for v in accepted_recipients.values() if v > 1)
    result = {
        "label": label, "run_id": rid, "quota_per_zone": quota, "channels": channels,
        "audience_members": n_aud, "audience_seconds": round(t_audience, 1),
        "dispatch_wall_seconds": round(t_dispatch, 1), "run_status": r2.get("status"),
        "db_by_status": by_status, "mock_submissions": len(sub),
        "mock_accepted": sum(1 for m in sub if m.get("accepted")),
        "recipients_accepted_more_than_once": dup_recipients,
        "tps_all": per_second(ts), "tps_by_port": {str(k): per_second(v) for k, v in by_port.items()},
        "reconciled_sent_vs_mock_accepted": by_status.get("SENT", 0) == sum(1 for m in sub if m.get("accepted")),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{label}.json").write_text(json.dumps(result, indent=1, default=str))
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
