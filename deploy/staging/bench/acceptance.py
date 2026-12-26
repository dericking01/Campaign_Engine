"""Phase 3-4 integrated staging acceptance (STAGING ONLY, mock gateway).

Drives the whole system through the portal API the way an operator would,
with the scheduler's staging test clock to simulate consecutive days
(Africa/Dar_es_Salaam), and checks every outcome in the database and at
the mock gateway:

  import   update an existing base from a server-drop file
  config   two approved + automation-authorised recurring campaigns
           (A stops carry-over at the next window, B continues it), one
           unapproved campaign C; per-channel content with segment check
  day 0    automatic preparation, generation, start, dispatch, completion;
           eligibility change between refreshes (final subscriber check);
           worker restarts mid-run; manual run refused while one is active
  day 1    dispatch kill switch holds a running run; window close pauses it
  day 2    carry-over: A stopped + new run; B resumed, new run skipped (overlap)
  day 3    missed window skipped
  day 4    automation master switch off -> nothing; on again; editing A voids
           its approval -> A skipped, B runs
  day 6    schedules past their end date -> COMPLETED
  alerts   a worker stopped -> alert to the (mock) OTLP collector, recovery
  reports  run report, CSV export and dashboard from real data

Usage: python3 acceptance.py   (writes fixtures/out/bench/acceptance_<ts>.json)
Every MSISDN used is synthetic (staging fixtures / 255799xxxxxx).
"""

from __future__ import annotations

import csv
import json
import random
import shutil
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import stg

EAT = ZoneInfo("Africa/Dar_es_Salaam")
ZONES = ["CENTRAL", "COAST", "DAR", "LAKE", "NORTH", "SOUTH", "WEST", "ZNZ"]
PER_ZONE = 25
INCOMING = Path("/data/campaign-staging/incoming")
OUT = stg.ROOT / "deploy/staging/fixtures/out/bench"
RESULTS: list[dict] = []
D0 = (datetime.now(EAT) + timedelta(days=1)).date()


def check(name: str, ok: bool, detail=None) -> bool:
    RESULTS.append({"check": name, "PASS": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f"  {detail}" if detail is not None else ""), flush=True)
    return ok


def call(method, path, body=None, expect=200):
    s, r = stg.api(method, path, body)
    assert s == expect, f"{method} {path} -> {s}: {r}"
    return r


def set_clock(day: int, hh: int, mm: int) -> None:
    target = datetime.combine(D0 + timedelta(days=day), datetime.min.time(), EAT).replace(hour=hh, minute=mm)
    off = (target - datetime.now(timezone.utc)).total_seconds()
    call("PUT", "/api/v1/system/automation/clock-offset", {"offset_seconds": off})


def tick() -> dict:
    return call("POST", "/api/v1/system/automation/tick")


def decisions(cid: int, day: int) -> set[str]:
    d = (D0 + timedelta(days=day)).isoformat()
    rows = stg.psql(f"select action from campaign.schedule_executions where campaign_id={cid} and planned_date='{d}'")
    return {r[0] for r in rows}


def run_of(cid: int, day: int) -> dict | None:
    d = (D0 + timedelta(days=day)).isoformat()
    rows = stg.psql(f"select id, status, coalesce(status_reason,''), trigger from campaign.campaign_runs "
                    f"where campaign_id={cid} and run_date='{d}'")
    return {"id": int(rows[0][0]), "status": rows[0][1], "reason": rows[0][2], "trigger": rows[0][3]} if rows else None


def status(rid: int) -> str:
    return stg.scalar(f"select status from campaign.campaign_runs where id={rid}")


def counts(rid: int) -> dict:
    return {k: int(v) for k, v in stg.psql(
        f"select status, count(*) from campaign.messages where campaign_run_id={rid} group by 1")}


def audience_size(rid: int) -> int:
    return int(stg.psql(f"select count(*) from campaign.audience_members where campaign_run_id={rid} and eligible")[0][0])


def mock_stats() -> dict:
    return stg.mock("GET", "/admin/stats")[1]


def wait_status(rid: int, wanted: tuple[str, ...], timeout=900) -> str:
    return stg.wait_for(lambda: (status(rid) in wanted, status(rid)), f"run {rid} -> {wanted}", timeout=timeout,
                        every=2)


def wait_decision(cid: int, day: int, action: str, timeout=120) -> bool:
    try:
        stg.wait_for(lambda: (action in decisions(cid, day), None), f"{cid}/{day}/{action}", timeout=timeout,
                     every=2)
        return True
    except Exception:  # noqa: BLE001
        return False


def tick_until(cid: int, day: int, action: str, timeout=120) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        tick()
        if action in decisions(cid, day):
            return True
        time.sleep(3)
    return False


def make_campaign(name: str, *, sms_text: str, continue_next: bool, approve: bool, automation: bool) -> int:
    body = {"name": f"ACC {name} {int(time.time())}", "channels": ["SMS"], "base_id": 1,
            "zone_allocations": [{"zone_code": z, "allocation_value": PER_ZONE} for z in ZONES],
            "zone_quota_mode": "ABSOLUTE", "product_exclusion_codes": ["AFYACALL_SUBSCRIBER"],
            "message_template": "STAGING acceptance default - synthetic",
            "channel_messages": {"SMS": sms_text}, "cooldown_days": 7}
    c = call("POST", "/api/v1/campaigns", body, expect=201)
    sched = {"schedule_type": "RECURRING", "weekdays": [1, 2, 3, 4, 5, 6, 7], "start_date": D0.isoformat(),
             "end_date": (D0 + timedelta(days=5)).isoformat(), "window_start": "08:00", "window_end": "20:00",
             "prepare_minutes_before": 30, "continue_next_window": continue_next, "catch_up_missed": False}
    call("PUT", f"/api/v1/campaigns/{c['id']}/schedule", sched)
    if approve:
        call("POST", f"/api/v1/campaigns/{c['id']}/approve", {"note": "acceptance", "automation_enabled": automation})
    return c["id"]


def compose(*args):
    subprocess.run([str(stg.ROOT / "deploy/staging/stagingctl.sh"), "compose", *args], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main() -> int:
    t0 = time.time()
    stg.set_switch("dispatch_enabled", True)
    stg.set_switch("automation_enabled", True)
    call("POST", "/api/v1/subscriptions/sync", {"product_code": "AFYACALL_SUBSCRIBER"})

    # ---- import: update existing base 1 from a new server-drop file ----------
    src = INCOMING / "base_main.csv"
    fname = f"base_update_{int(time.time())}.csv"
    with open(src) as f, open(OUT / fname, "w", newline="") as g:
        rows = list(csv.reader(f))
        w = csv.writer(g)
        w.writerow(rows[0])
        w.writerows(rows[1:4801])
        rnd = random.Random(time.time_ns())  # new content -> new file hash -> a real new import
        for _ in range(150):
            w.writerow([f"255799{rnd.randrange(10**6):06d}", rnd.choice(ZONES), "R1", "F", "30", "LOW"])
    shutil.copy(OUT / fname, INCOMING / fname)
    subprocess.run(["chown", "10001:10001", str(INCOMING / fname)], check=True)
    (INCOMING / fname).chmod(0o640)
    before_v = stg.scalar("select max(id) from campaign.base_versions where base_id=1")
    imp = stg.import_from_drop(fname, "BASE", {"base_id": 1}, timeout=900)
    after_v = stg.scalar("select id from campaign.base_versions where base_id=1 and is_current")
    members = int(stg.scalar("select count(*) from campaign.base_members m join campaign.base_versions v "
                             "on v.id=m.base_version_id where v.base_id=1 and v.is_current"))
    check("import_updates_existing_base", imp["status"] == "READY" and after_v != before_v and members >= 4900,
          {"status": imp["status"], "version": f"{before_v}->{after_v}", "members": members})

    # ---- configuration -------------------------------------------------------
    prev = call("POST", "/api/v1/campaigns/content-preview",
                {"channels": ["SMS"], "channel_messages": {"SMS": "Habari! Afya yako ni muhimu " * 6}})
    check("content_segments_counted", prev["channels"]["SMS"]["segments"] == 2 and not prev["errors"],
          prev["channels"]["SMS"])
    bad = stg.api("POST", "/api/v1/campaigns/content-preview",
                  {"channels": ["SMS"], "channel_messages": {"SMS": "x" * 1200}, "sender_id": "WAY-TOO-LONG-ID"})[1]
    check("content_and_sender_validation", len(bad["errors"]) >= 2, bad["errors"])

    A = make_campaign("A-stop", sms_text="STAGING acceptance A - synthetic", continue_next=False, approve=True,
                      automation=True)
    B = make_campaign("B-continue", sms_text="STAGING acceptance B - synthetic", continue_next=True, approve=True,
                      automation=True)
    C = make_campaign("C-unapproved", sms_text="STAGING acceptance C - synthetic", continue_next=False,
                      approve=False, automation=False)
    s, r = stg.api("POST", "/api/v1/campaign-runs", {"campaign_id": C, "run_date": D0.isoformat()})
    if s in (200, 201):
        stg.wait_for(lambda: (status(r["id"]) in ("READY", "FAILED"), None), "C ready", timeout=300)
        s2, r2 = stg.api("POST", f"/api/v1/campaign-runs/{r['id']}/start")
        check("unapproved_manual_start_refused", s2 >= 400 and "approv" in str(r2), {"start_http": s2, "detail": r2})
        stg.api("POST", f"/api/v1/campaign-runs/{r['id']}/stop")
    else:
        check("unapproved_manual_start_refused", False, {"create_http": s, "detail": r})

    # ---- day 0: automatic preparation -> start -> completion ------------------
    mock0 = mock_stats()
    set_clock(0, 7, 40)
    ok = tick_until(A, 0, "RUN_CREATED") and tick_until(B, 0, "RUN_CREATED")
    check("d0_runs_prepared_automatically", ok, {"A": sorted(decisions(A, 0)), "B": sorted(decisions(B, 0))})
    check("d0_unapproved_campaign_skipped", "SKIPPED_NOT_AUTHORISED" in decisions(C, 0), sorted(decisions(C, 0)))
    rA, rB = run_of(A, 0), run_of(B, 0)
    wait_status(rA["id"], ("READY",))
    wait_status(rB["id"], ("READY",))
    check("d0_not_started_before_window", status(rA["id"]) == "READY" and "STARTED" not in decisions(A, 0))
    s, r = stg.api("POST", "/api/v1/campaign-runs", {"campaign_id": A, "run_date": (D0 + timedelta(days=9)).isoformat()})
    check("overlapping_manual_run_refused", s == 409, {"http": s})

    # eligibility change between projection refreshes: one audience member subscribes now
    victim = stg.scalar(f"select customer_msisdn from campaign.audience_members where campaign_run_id={rA['id']} "
                        "and eligible order by customer_msisdn limit 1")
    stg.psql(f"""insert into subscription.subscribers (id, customer_msisdn, plan_code, created_at, updated_at,
                 retry_count, total_charge_attempts, successful_charge_count, billing_priority)
                 select max(id) + 1, '{victim}', '921465_P02', now(), now(), 0, 0, 0, 0 from subscription.subscribers""")

    set_clock(0, 8, 5)
    ok = tick_until(A, 0, "STARTED") and tick_until(B, 0, "STARTED")
    check("d0_started_in_window", ok)
    time.sleep(1)
    subprocess.run(["docker", "restart", f"{stg.PROJECT}-worker-dispatch-sms-1", f"{stg.PROJECT}-worker-rotation-1"],
                   check=True, stdout=subprocess.DEVNULL)  # worker restarts mid-run
    for r_ in (rA, rB):
        wait_status(r_["id"], ("COMPLETED",), timeout=900)
    cA, cB = counts(rA["id"]), counts(rB["id"])
    victim_status = stg.psql(f"select status, coalesce(suppression_reason,'') from campaign.messages "
                             f"where campaign_run_id={rA['id']} and customer_msisdn='{victim}'")
    pending = ("CREATED", "QUEUED", "SUBMITTING", "RETRYING")
    # audience size shrinks as repeated acceptance runs use the base up under the
    # 7-day cooldown: completeness = every eligible member reached a final state
    sizeA, sizeB = audience_size(rA["id"]), audience_size(rB["id"])
    check("d0_completed_after_worker_restarts",
          cA.get("SENT", 0) + cA.get("SUPPRESSED", 0) == sizeA > 0 and not any(k in pending for k in cA)
          and cB.get("SENT", 0) + cB.get("SUPPRESSED", 0) == sizeB > 0 and not any(k in pending for k in cB),
          {"A": cA, "A_audience": sizeA, "B": cB, "B_audience": sizeB})
    check("final_subscriber_check_suppresses_new_subscriber",
          victim_status and victim_status[0][0] == "SUPPRESSED", victim_status)
    stg.psql(f"delete from subscription.subscribers where customer_msisdn='{victim}' and plan_code='921465_P02'")
    m1 = mock_stats()
    check("d0_no_duplicate_submissions", m1["duplicates"] == mock0["duplicates"],
          {"duplicates_before": mock0["duplicates"], "after": m1["duplicates"]})
    overlap = stg.psql(f"select customer_msisdn from campaign.messages where campaign_run_id={rA['id']} and status='SENT' "
                       f"intersect select customer_msisdn from campaign.messages where campaign_run_id={rB['id']} "
                       "and status='SENT'")
    check("cooldown_prevents_same_customer_twice_same_day", len(overlap) == 0, {"overlap": len(overlap)})

    # ---- day 1: kill switch holds dispatch, window close pauses ---------------
    set_clock(1, 7, 40)
    ok = tick_until(A, 1, "RUN_CREATED") and tick_until(B, 1, "RUN_CREATED")
    rA1, rB1 = run_of(A, 1), run_of(B, 1)
    wait_status(rA1["id"], ("READY",))
    wait_status(rB1["id"], ("READY",))
    # rotation = nobody actually contacted on day 0 is selected again on day 1;
    # day-0 members that were never sent (e.g. suppressed) may legitimately return
    rot = stg.psql(f"select count(*) from campaign.audience_members a1 join campaign.messages m0 "
                   f"on m0.customer_msisdn=a1.customer_msisdn where a1.campaign_run_id={rA1['id']} "
                   f"and m0.campaign_run_id={rA['id']} and m0.status='SENT' and a1.eligible")
    unc = stg.psql(f"select count(*) from campaign.audience_members a1 join campaign.audience_members a0 "
                   f"on a0.customer_msisdn=a1.customer_msisdn where a1.campaign_run_id={rA1['id']} "
                   f"and a0.campaign_run_id={rA['id']} and a1.eligible and a0.eligible")
    check("d1_rotation_new_customers", ok and int(rot[0][0]) == 0,
          {"contacted_repeats": int(rot[0][0]), "uncontacted_returning": int(unc[0][0])})
    stg.set_switch("dispatch_enabled", False)
    time.sleep(3)
    before = mock_stats()["total"]
    set_clock(1, 8, 5)
    tick_until(A, 1, "STARTED")
    tick_until(B, 1, "STARTED")
    time.sleep(15)
    held = mock_stats()["total"] - before
    check("dispatch_kill_switch_holds_submissions", held == 0 and status(rA1["id"]) == "RUNNING",
          {"submissions_while_off": held, "A": status(rA1["id"])})
    set_clock(1, 20, 1)
    tick()
    ok = wait_decision(A, 1, "PAUSED_WINDOW_CLOSED", 60) and wait_decision(B, 1, "PAUSED_WINDOW_CLOSED", 60)
    check("window_close_pauses_runs", ok and status(rA1["id"]) == "PAUSED",
          {"A": run_of(A, 1), "B": run_of(B, 1)})
    stg.set_switch("dispatch_enabled", True)

    # ---- day 2: carry-over handling ------------------------------------------
    set_clock(2, 7, 40)
    tick_until(A, 2, "RUN_CREATED")
    tick_until(B, 2, "SKIPPED_OVERLAP")
    check("carryover_stopped_when_not_continuing", status(rA1["id"]) == "CANCELLED"
          and {"CARRYOVER_STOPPED", "RUN_CREATED"} <= decisions(A, 2), sorted(decisions(A, 2)))
    check("carryover_blocks_new_run_when_continuing", "SKIPPED_OVERLAP" in decisions(B, 2) and run_of(B, 2) is None,
          sorted(decisions(B, 2)))
    rA2 = run_of(A, 2)
    wait_status(rA2["id"], ("READY",))
    set_clock(2, 8, 5)
    tick_until(B, 2, "CARRYOVER_RESUMED")
    tick_until(A, 2, "STARTED")
    wait_status(rB1["id"], ("COMPLETED",), timeout=900)
    wait_status(rA2["id"], ("COMPLETED",), timeout=900)
    cB1 = counts(rB1["id"])
    check("carryover_resumed_and_completed", "CARRYOVER_RESUMED" in decisions(B, 2) and cB1.get("SENT", 0) > 0
          and not any(k in ("CREATED", "QUEUED", "SUBMITTING", "RETRYING") for k in cB1), cB1)

    # ---- day 3: missed window --------------------------------------------------
    set_clock(3, 9, 0)
    ok = tick_until(A, 3, "SKIPPED_MISSED") and tick_until(B, 3, "SKIPPED_MISSED")
    check("missed_window_skipped", ok and run_of(A, 3) is None, {"A": sorted(decisions(A, 3))})

    # ---- day 4: automation off, then edit voids approval ---------------------
    stg.set_switch("automation_enabled", False)
    set_clock(4, 7, 40)
    for _ in range(3):
        tick()
        time.sleep(2)
    check("automation_master_switch_off_does_nothing", not decisions(A, 4) and not decisions(B, 4)
          and run_of(A, 4) is None)
    detail = call("GET", f"/api/v1/campaigns/{A}/detail")
    edit = {k: detail[k] for k in ("name", "description", "channels", "base_id", "product_exclusion_codes",
                                   "dnd_list_id", "cooldown_days", "cooldown_category", "zone_quota_mode",
                                   "daily_target", "priority", "sender_id", "include_staff_notifications")}
    edit.update(zone_allocations=detail["zone_allocations"], message_template=detail["message_template"],
                channel_messages={"SMS": "STAGING acceptance A edited - synthetic"})
    a_after = call("PUT", f"/api/v1/campaigns/{A}", edit)
    stg.set_switch("automation_enabled", True)
    check("edit_voids_approval_and_automation", a_after["approval_status"] == "PENDING_APPROVAL"
          and not a_after["automation_enabled"], {k: a_after[k] for k in ("approval_status", "automation_enabled")})
    tick_until(A, 4, "SKIPPED_NOT_AUTHORISED")
    tick_until(B, 4, "RUN_CREATED")
    check("edited_campaign_not_run_until_reapproved", run_of(A, 4) is None and run_of(B, 4) is not None,
          {"A": sorted(decisions(A, 4)), "B": sorted(decisions(B, 4))})
    rB4 = run_of(B, 4)
    wait_status(rB4["id"], ("READY",))
    set_clock(4, 8, 5)
    tick_until(B, 4, "STARTED")
    wait_status(rB4["id"], ("COMPLETED",), timeout=900)

    # ---- day 6: schedules finish ----------------------------------------------
    set_clock(6, 7, 40)
    tick()
    st = dict(stg.psql(f"select campaign_id, status from campaign.schedules where campaign_id in ({A},{B})"))
    check("schedules_complete_after_end_date", st.get(str(B)) == "COMPLETED", st)

    # ---- alerts ---------------------------------------------------------------
    otlp0 = len(stg.mock("GET", "/admin/otlp?limit=1000000")[1])
    compose("stop", "worker-analytics")
    fired = False
    for _ in range(40):
        call("POST", "/api/v1/system/alerts/evaluate")
        if any(a["alert_key"] == "worker_unavailable:analytics" for a in call("GET", "/api/v1/system/alerts")):
            fired = True
            break
        time.sleep(5)
    recs = stg.mock("GET", "/admin/otlp?limit=1000000")[1]
    check("alert_fires_to_existing_collector", fired and any(r.get("alert.key") == "worker_unavailable:analytics"
          and r.get("alert.state") == "firing" for r in recs), {"otlp_records_new": len(recs) - otlp0})
    call("POST", "/api/v1/system/alerts/evaluate")
    now_recs = stg.mock("GET", "/admin/otlp?limit=1000000")[1]  # newest first
    new_recs = now_recs[: len(now_recs) - otlp0]
    dup = [r for r in new_recs if r.get("alert.key") == "worker_unavailable:analytics"]
    check("alert_not_repeated_while_open", len(dup) == 1, {"notifications": len(dup)})
    compose("start", "worker-analytics")
    resolved = False
    for _ in range(40):
        call("POST", "/api/v1/system/alerts/evaluate")
        if not any(a["alert_key"] == "worker_unavailable:analytics" for a in call("GET", "/api/v1/system/alerts")):
            resolved = True
            break
        time.sleep(5)
    recs = stg.mock("GET", "/admin/otlp?limit=1000000")[1]
    check("alert_recovery_notified", resolved and any(r.get("alert.key") == "worker_unavailable:analytics"
          and r.get("alert.state") == "resolved" for r in recs))

    # ---- reports ----------------------------------------------------------------
    rep = call("GET", f"/api/v1/reports/runs/{rA['id']}")
    zones_in_run = {z for (z,) in stg.psql(f"select distinct zone from campaign.audience_members "
                                         f"where campaign_run_id={rA['id']} and eligible")}
    check("run_report_breakdowns", rep["gateway_accepted"] == cA.get("SENT", 0) > 0
          and set(rep["by_zone"]) >= zones_in_run
          and rep["suppression_reasons"].get("ALREADY_SUBSCRIBED", 0) >= 1,
          {"accepted": rep["gateway_accepted"], "zones": sorted(rep["by_zone"]), "supp": rep["suppression_reasons"]})
    import urllib.request
    req = urllib.request.Request(f"{stg.st.BASE}/api/v1/reports/runs/{rA['id']}/export.csv?kind=zones",
                                 headers={"Authorization": f"Bearer {stg.token()}"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        csv_text = resp.read().decode()
    check("csv_export", csv_text.startswith("zone,status,count") and "DAR" in csv_text, csv_text.splitlines()[:3])
    dash = call("GET", "/api/v1/dashboard/summary")
    check("dashboard_real_data", dash["switches"]["dispatch_enabled"] and "workers" in dash,
          {"runs_today": len(dash["runs_today"]), "alerts": len(dash["open_alerts"])})

    # ---- cleanup ------------------------------------------------------------
    call("PUT", "/api/v1/system/automation/clock-offset", {"offset_seconds": 0})
    stg.set_switch("automation_enabled", False)
    for cid in (A, B, C):
        stg.api("POST", f"/api/v1/campaigns/{cid}/archive")
    (INCOMING / fname).unlink(missing_ok=True)

    passed = sum(r["PASS"] for r in RESULTS)
    summary = {"started": datetime.fromtimestamp(t0, timezone.utc).isoformat(), "duration_s": round(time.time() - t0),
               "simulated_days_from": D0.isoformat(), "campaigns": {"A": A, "B": B, "C": C},
               "passed": passed, "total": len(RESULTS), "checks": RESULTS}
    out = OUT / f"acceptance_{datetime.now():%Y%m%d_%H%M}.json"
    out.write_text(json.dumps(summary, indent=1, default=str))
    print(f"{passed}/{len(RESULTS)} checks passed -> {out}")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        try:
            stg.api("PUT", "/api/v1/system/automation/clock-offset", {"offset_seconds": 0})
            stg.set_switch("automation_enabled", False)
            stg.set_switch("dispatch_enabled", True)
        except Exception:  # noqa: BLE001
            pass
