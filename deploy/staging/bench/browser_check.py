"""Authenticated browser verification of the major portal workflows
(STAGING ONLY). Real login with password + SMS 2FA (code read from the
mock gateway), then every major page is exercised and screenshotted to
fixtures/out/bench/browser/.

Needs the `playwright` package and a Chromium build (not a project
dependency):  python -m pip install playwright
  CHROMIUM=/path/to/chrome python3 browser_check.py [campaign_id run_id]
"""

from __future__ import annotations

import glob
import json
import os
import sys
import time

from playwright.sync_api import expect, sync_playwright

import stg

st = stg.st
OUT = stg.ROOT / "deploy/staging/fixtures/out/bench/browser"
RESULTS: list[dict] = []


def check(name, fn):
    try:
        detail = fn()
        RESULTS.append({"check": name, "PASS": True, "detail": detail})
        print("PASS", name, detail or "", flush=True)
    except Exception as exc:  # noqa: BLE001
        RESULTS.append({"check": name, "PASS": False, "detail": str(exc)[:300]})
        print("FAIL", name, str(exc)[:300], flush=True)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    campaign_id = int(sys.argv[1]) if len(sys.argv) > 1 else int(stg.scalar(
        "select id from campaign.campaigns where approval_status='APPROVED' order by id desc limit 1"))
    run_id = int(sys.argv[2]) if len(sys.argv) > 2 else int(stg.scalar(
        "select id from campaign.campaign_runs where status='COMPLETED' order by id desc limit 1"))
    exe = os.environ.get("CHROMIUM") or glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome"))[0]
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=exe, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, ignore_https_errors=True)

        def shot(name):
            page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)

        def login():
            before = st.last_mock_id()
            page.goto(f"{st.BASE}/login")
            page.get_by_label("Email or phone number").fill(st.ENV["SUPER_EMAIL"])
            page.locator("input[autocomplete=current-password]").fill(st.ENV["SUPER_PASSWORD"])
            page.locator("button[type=submit]").click()
            code, _ = st.otp_for(st.ENV["SUPER_PHONE"], before)
            boxes = page.locator("input[maxlength='1']")
            boxes.first.wait_for(timeout=15000)
            for i, ch in enumerate(code):
                boxes.nth(i).fill(ch)
            if page.url.endswith("/login"):
                btn = page.locator("button[type=submit]")
                if btn.count():
                    btn.first.click()
            page.wait_for_url(lambda u: "/login" not in u, timeout=20000)
            return "password + SMS 2FA"
        check("login_with_2fa", login)

        def dashboard():
            page.goto(f"{st.BASE}/")
            expect(page.get_by_test_id("kpis")).to_be_visible(timeout=15000)
            expect(page.get_by_test_id("switches")).to_contain_text("Dispatch")
            expect(page.get_by_test_id("campaign-hours")).to_contain_text("08:00")
            shot("01_dashboard")
            return page.get_by_test_id("switches").inner_text().replace("\n", " ")[:120]
        check("dashboard_real_data", dashboard)

        def campaign_form():
            page.goto(f"{st.BASE}/campaigns")
            page.get_by_role("button", name="New Campaign").click()
            page.get_by_test_id("message-template").fill("Habari! Afya yako ni muhimu sana kwetu. " * 5)
            seg = page.get_by_test_id("segments-SMS")
            expect(seg).to_contain_text("segments", timeout=10000)
            shot("02_campaign_form_segments")
            txt = seg.inner_text()
            page.get_by_role("button", name="Cancel").click()
            return txt
        check("campaign_content_segment_counter", campaign_form)

        def campaign_detail():
            page.goto(f"{st.BASE}/campaigns")
            page.get_by_role("checkbox", name="Show archived").check()
            name = str(stg.scalar(f"select name from campaign.campaigns where id={campaign_id}"))
            # The campaign table paginates; narrow it to the target first.
            page.get_by_test_id("table-search").fill(name)
            row = page.locator("tr", has_text=name).first
            row.get_by_role("button", name="View").click()
            expect(page.get_by_test_id("approval-badge")).to_be_visible(timeout=10000)
            expect(page.get_by_test_id("schedule-editor")).to_contain_text("Schedule")
            shot("03_campaign_detail_approval_schedule")
            return page.get_by_test_id("approval-badge").inner_text()
        check("campaign_detail_approval_schedule", campaign_detail)

        def monitor():
            page.goto(f"{st.BASE}/runs?run={run_id}")
            expect(page.get_by_test_id("run-monitor")).to_be_visible(timeout=15000)
            expect(page.get_by_test_id("kpi-Progress")).to_contain_text("%")
            shot("04_execution_monitor")
            return page.get_by_test_id("kpi-Gateway accepted").inner_text()
        check("execution_monitor_report", monitor)

        def operations():
            page.goto(f"{st.BASE}/settings")
            expect(page.get_by_test_id("switch-dispatch_enabled")).to_be_visible(timeout=15000)
            expect(page.get_by_test_id("switch-automation_enabled")).to_be_visible()
            expect(page.get_by_test_id("campaign-hours")).to_contain_text("18:30")
            shot("05_settings_operations")
            return page.get_by_test_id("campaign-hours").inner_text().replace("\n", " ")[:160]
        check("operations_kill_switches", operations)

        def other_pages():
            seen = {}
            for path, text in (("/dnd", "DND"), ("/imports", "Column mapping"), ("/reports", "Campaign outcomes"),
                               ("/audit", "Audit")):
                page.goto(f"{st.BASE}{path}")
                expect(page.get_by_text(text).first).to_be_visible(timeout=15000)
                shot(f"06{path.replace('/', '_')}")
                seen[path] = "ok"
            return seen
        check("dnd_imports_reports_audit_pages", other_pages)
        browser.close()

    passed = sum(r["PASS"] for r in RESULTS)
    (OUT / "browser_check.json").write_text(json.dumps({"at": time.time(), "campaign_id": campaign_id,
                                                         "run_id": run_id, "results": RESULTS}, indent=1))
    print(f"{passed}/{len(RESULTS)} browser checks passed")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
