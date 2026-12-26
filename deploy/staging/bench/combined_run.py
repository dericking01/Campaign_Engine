"""Phase 2 benchmark C: SMS, IVR and DOCTOR at the same time, sized to the
channel allocations (140/40/20 TPS, global 200), on the 17M benchmark base.

Usage: python3 combined_run.py <total_messages> <label>

Three campaigns (one per channel, distinct message text so the mock's
records can be attributed) get 70% / 20% / 10% of the total, so all three
should finish together at the 200 TPS global ceiling. Audiences are
generated first, then all runs are started together. Measures per-channel
and global TPS at gateway arrival and reconciles each run against the mock.
"""

from __future__ import annotations

import collections
import json
import sys
import time
from datetime import date

import stg
from sms_run import BENCH_BASE, OUT, ZONES, mock_records_since, parse_ts, per_second

SPLIT = {"SMS": 0.70, "IVR": 0.20, "DOCTOR": 0.10}
PREFIX = "STAGING bench C"


def main() -> None:
    total, label = int(sys.argv[1]), sys.argv[2]
    base_id = int(stg.psql(f"select id from campaign.bases where name='{BENCH_BASE}'")[0][0])
    _, m0 = stg.mock("GET", "/admin/stats")
    mock_before = m0.get("last_id") or m0["total"]
    runs: dict[str, int] = {}
    t0 = time.time()
    for ch, share in SPLIT.items():
        per_zone = int(total * share) // len(ZONES)
        body = {"name": f"BENCH {label} {ch} {int(time.time())}", "channels": [ch], "base_id": base_id,
                "zone_allocations": [{"zone_code": z, "allocation_value": per_zone} for z in ZONES],
                "zone_quota_mode": "ABSOLUTE", "product_exclusion_codes": ["AFYACALL_SUBSCRIBER"],
                "message_template": f"{PREFIX} {ch} - synthetic", "cooldown_days": 7}
        s, c = stg.api("POST", "/api/v1/campaigns", body)
        assert s in (200, 201), (s, c)
        stg.approve(c["id"])  # Phase 3: every run start needs an approved campaign
        s, run = stg.api("POST", "/api/v1/campaign-runs",
                         {"campaign_id": c["id"], "run_date": date.today().isoformat()})
        assert s in (200, 201), (s, run)
        runs[ch] = run["id"]
        # generate sequentially (one base advisory lock); wait for READY
        stg.wait_for(lambda rid=run["id"]: (stg.api("GET", f"/api/v1/campaign-runs/{rid}")[1].get("status")
                                            in ("READY", "FAILED"), None), f"{ch} audience", timeout=7200, every=2)
    t_aud = time.time() - t0
    print(f"audiences ready in {t_aud:.1f}s: {runs}", flush=True)

    t1 = time.time()
    for ch, rid in runs.items():
        s, st = stg.api("POST", f"/api/v1/campaign-runs/{rid}/start")
        assert s in (200, 202), (ch, s, st)

    def done():
        sts = {ch: stg.api("GET", f"/api/v1/campaign-runs/{rid}")[1].get("status") for ch, rid in runs.items()}
        return all(v in ("COMPLETED", "FAILED", "CANCELLED") for v in sts.values()), sts
    final = stg.wait_for(done, "combined dispatch", timeout=8 * 3600, every=10)
    t_disp = time.time() - t1

    sub = mock_records_since(mock_before, PREFIX)
    by_ch: dict[str, list[float]] = collections.defaultdict(list)
    acc_by_ch: collections.Counter = collections.Counter()
    result = {"label": label, "total_requested": total, "runs": runs, "final_status": final,
              "audience_seconds": round(t_aud, 1), "dispatch_wall_seconds": round(t_disp, 1)}
    all_ts = []
    for ch, rid in runs.items():
        counts = {k: int(v) for k, v in stg.psql(
            f"select status, count(*) from campaign.messages where campaign_run_id={rid} group by 1")}
        result[ch] = {"run_id": rid, "db_by_status": counts}
    for m in sub:
        all_ts.append(parse_ts(m))
        by_ch[m["channel_tag"]].append(parse_ts(m))
        if m.get("accepted"):
            acc_by_ch[m["channel_tag"]] += 1
    for ch in runs:
        result[ch]["tps"] = per_second(by_ch.get(ch, []))
        result[ch]["mock_accepted"] = acc_by_ch.get(ch, 0)
        result[ch]["reconciled"] = result[ch]["db_by_status"].get("SENT", 0) == acc_by_ch.get(ch, 0)
    result["global_tps"] = per_second(all_ts)
    dup = collections.Counter((m["to"], m["channel_tag"]) for m in sub if m.get("accepted"))
    result["recipient_channel_accepted_more_than_once"] = sum(1 for v in dup.values() if v > 1)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{label}.json").write_text(json.dumps(result, indent=1, default=str))
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
