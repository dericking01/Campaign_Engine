"""STAGING ONLY: mandatory campaign hours (08:00-18:30 EAT) end to end with the
mock Kannel. Uses the staging scheduler clock offset to place the boundary a
few seconds ahead, then checks that no gateway request starts after it, that
running runs are paused with their queue intact, that manual start/resume is
refused outside hours, and that the run resumes and completes in the next
window without duplicates.

    python3 hours_check.py
"""

import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import stg

EAT = ZoneInfo("Africa/Dar_es_Salaam")
BASE = "BENCH National 17M"
ZONES = ["CENTRAL", "LAKE", "NORTHERN", "SOUTH"]
results = []


def check(name, ok, detail=None):
    results.append({"check": name, "PASS": bool(ok), "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'} {name} {json.dumps(detail, default=str) if detail is not None else ''}", flush=True)


def call(m, p, body=None, expect=(200, 201, 202)):
    s, r = stg.api(m, p, body)
    assert s in expect, f"{m} {p} -> {s}: {r}"
    return r


def offset_to(local_dt: datetime) -> float:
    off = (local_dt - datetime.now(timezone.utc)).total_seconds()
    call("PUT", "/api/v1/system/automation/clock-offset", {"offset_seconds": off})
    return off


def mock_last() -> int:
    s, st = stg.mock("GET", "/admin/stats")
    return st.get("last_id") or st["total"]


def status(rid):
    return call("GET", f"/api/v1/campaign-runs/{rid}")


def main() -> int:
    base_id = int(stg.scalar(f"select id from campaign.bases where name='{BASE}'"))
    day = date.today() + timedelta(days=30)
    try:
        stg.set_switch("dispatch_enabled", True)
        # 1. outside hours: manual start refused
        offset_to(datetime.combine(day, datetime.min.time(), EAT).replace(hour=7, minute=58))
        c = call("POST", "/api/v1/campaigns", {
            "name": f"HOURS {int(time.time())}", "channels": ["SMS"], "base_id": base_id,
            "zone_allocations": [{"zone_code": z, "allocation_value": 2000} for z in ZONES],
            "zone_quota_mode": "ABSOLUTE", "product_exclusion_codes": ["AFYACALL_SUBSCRIBER"],
            "message_template": "STAGING campaign hours check - synthetic", "cooldown_days": 7})
        stg.approve(c["id"])
        run = call("POST", "/api/v1/campaign-runs", {"campaign_id": c["id"], "run_date": day.isoformat()})
        rid = run["id"]
        stg.wait_for(lambda: (status(rid)["status"] == "READY", status(rid)), "audience READY (allowed outside hours)",
                     timeout=900, every=2)
        check("audience_preparation_allowed_outside_hours", True)
        s, r = stg.api("POST", f"/api/v1/campaign-runs/{rid}/start")
        check("manual_start_refused_before_0800", s == 409 and "campaign hours" in str(r), {"http": s})

        # 2. start just before closing; boundary 20 s ahead
        offset_to(datetime.combine(day, datetime.min.time(), EAT).replace(hour=18, minute=29, second=40))
        boundary = time.time() + 20
        call("POST", f"/api/v1/campaign-runs/{rid}/start")
        while time.time() < boundary + 0.05:
            time.sleep(0.05)
        at_boundary = mock_last()
        time.sleep(15)
        after = mock_last()
        stg.wait_for(lambda: (status(rid)["status"] == "PAUSED", status(rid)), "auto-pause at 18:30", timeout=120, every=2)
        st = status(rid)
        cnt = dict((k, int(v)) for k, v in stg.psql(
            f"select status, count(*) from campaign.messages where campaign_run_id={rid} group by 1"))
        late = int(stg.scalar(f"""select count(*) from campaign.message_attempts where campaign_run_id={rid}
                                  and attempted_at > to_timestamp({boundary + 2})"""))
        check("no_gateway_request_after_1830", after == at_boundary and late == 0,
              {"mock_at_boundary": at_boundary, "mock_15s_later": after, "attempts_recorded_after_boundary+2s": late})
        check("run_paused_at_1830_queue_kept", st["status"] == "PAUSED" and "campaign hours" in (st.get("status_reason") or "")
              and cnt.get("QUEUED", 0) + cnt.get("RETRYING", 0) > 0, {"reason": st.get("status_reason"), "messages": cnt})
        s, r = stg.api("POST", f"/api/v1/campaign-runs/{rid}/resume")
        check("manual_resume_refused_after_1830", s == 409 and "campaign hours" in str(r), {"http": s})

        # 3. dispatcher restart while closed: still nothing sent
        import subprocess
        subprocess.run(["docker", "restart", f"{stg.PROJECT}-worker-dispatch-sms-1", f"{stg.PROJECT}-worker-retry-scheduler-1"],
                       check=True, stdout=subprocess.DEVNULL)
        time.sleep(20)
        check("worker_restart_outside_hours_sends_nothing", mock_last() == after, {"mock": mock_last()})

        # 4. next morning: refused at 07:59:50, allowed from 08:00, completes, no duplicates
        offset_to(datetime.combine(day + timedelta(days=1), datetime.min.time(), EAT).replace(hour=7, minute=59, second=50))
        s, _ = stg.api("POST", f"/api/v1/campaign-runs/{rid}/resume")
        check("resume_refused_0759", s == 409, {"http": s})
        time.sleep(12)
        s, _ = stg.api("POST", f"/api/v1/campaign-runs/{rid}/resume")
        check("resume_allowed_from_0800", s in (200, 202), {"http": s})
        stg.wait_for(lambda: (status(rid)["status"] in ("COMPLETED", "FAILED"), status(rid)), "completion", timeout=900, every=3)
        cnt = dict((k, int(v)) for k, v in stg.psql(
            f"select status, count(*) from campaign.messages where campaign_run_id={rid} group by 1"))
        dup = int(stg.scalar(f"""select count(*) from (select message_id from campaign.message_attempts
                                 where campaign_run_id={rid} and outcome='SENT' group by 1 having count(*)>1) x"""))
        check("completed_next_window_no_duplicates", status(rid)["status"] == "COMPLETED" and dup == 0,
              {"messages": cnt, "duplicate_sends": dup})
    finally:
        call("PUT", "/api/v1/system/automation/clock-offset", {"offset_seconds": 0})
    print(f"{sum(r['PASS'] for r in results)}/{len(results)} checks passed")
    return 0 if all(r["PASS"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
