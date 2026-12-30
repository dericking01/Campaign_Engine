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
THEME_KEY = "lumen-theme"  # frontend/src/lib/theme.tsx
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
            try:  # the code auto-submits once complete
                page.wait_for_url(lambda u: "/login" not in u, timeout=5000)
            except Exception:  # noqa: BLE001
                btn = page.locator("button[type=submit]:enabled")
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
            page.get_by_role("radio", name="Write the message").click()
            page.get_by_test_id("message-template").fill("Habari! Afya yako ni muhimu sana kwetu. " * 5)
            seg = page.get_by_test_id("segments-SMS")
            expect(seg).to_contain_text("segments", timeout=10000)
            shot("02_campaign_form_segments")
            txt = seg.inner_text()
            page.get_by_role("button", name="Cancel").click()
            return txt
        check("campaign_content_segment_counter", campaign_form)

        def campaign_template_and_sender():
            page.goto(f"{st.BASE}/campaigns")
            page.get_by_role("button", name="New Campaign").click()
            expect(page.get_by_test_id("template-picker")).to_be_visible(timeout=10000)
            expect(page.get_by_test_id("template-select-SMS")).to_be_visible()
            href = page.get_by_test_id("create-template-link").get_attribute("href")
            assert href == "/templates?new=1", href
            sender = page.get_by_test_id("sender-id")
            expect(sender.locator("option").first).to_contain_text("SMS 15723", timeout=10000)
            default = sender.locator("option").first.inner_text()
            assert "SMS 15723" in default, default
            opts = sender.locator("option").all_inner_texts()
            shot("02b_campaign_template_sender")
            page.get_by_role("button", name="Cancel").click()
            return f"{default}; {len(opts)} sender options"
        check("campaign_template_picker_and_sender_dropdown", campaign_template_and_sender)

        def campaign_product_picker():
            page.goto(f"{st.BASE}/campaigns")
            page.get_by_role("button", name="New Campaign").click()
            picker = page.get_by_test_id("product-exclusion")
            expect(picker).not_to_contain_text("None", timeout=10000)
            picker.click()
            box = page.get_by_test_id("product-AFYACALL_SUBSCRIBER")
            expect(box).to_be_checked()
            n = page.locator("[data-testid^=product-AFYACALL_]").count()
            assert n >= 4, n
            box.uncheck()
            expect(page.get_by_text("current subscribers receive this campaign")).to_be_visible()
            shot("02c_campaign_product_picker")
            page.keyboard.press("Escape")
            page.get_by_role("button", name="Cancel").click()
            return f"{n} products, AFYACALL_SUBSCRIBER default"
        check("campaign_product_exclusion_dropdown", campaign_product_picker)

        def campaign_base_zones_and_estimate():
            raw = stg.scalar(
                "select string_agg(id || ':' || zones, ',') from (select b.id, count(distinct bm.territory) as zones "
                "from campaign.bases b join campaign.base_versions v on v.base_id=b.id and v.is_current "
                "join campaign.base_members bm on bm.base_version_id=v.id "
                "where bm.territory is not null group by b.id order by b.id limit 2) x")
            picks = [{"id": int(p.split(":")[0]), "zones": int(p.split(":")[1])} for p in str(raw).split(",")]
            page.goto(f"{st.BASE}/campaigns")
            page.get_by_role("button", name="New Campaign").click()
            page.get_by_test_id("base-picker").click()
            for b in picks:
                page.get_by_test_id(f"base-option-{b['id']}").check()
            page.keyboard.press("Escape")
            expect(page.get_by_test_id("zone-allocations")).to_be_visible(timeout=10000)
            inputs = page.locator("[data-testid^=zone-allocation-]")
            expect(inputs).to_have_count(sum(int(b["zones"]) for b in picks), timeout=15000)
            page.get_by_test_id("audience-estimate-run").click()
            row = page.locator("[data-testid^=estimate-]").first
            expect(row).to_be_visible(timeout=60000)
            n_rows = page.locator("[data-testid^=estimate-]").count()
            n_inputs = inputs.count()
            page.get_by_test_id("audience-estimate").scroll_into_view_if_needed()
            shot("02e_campaign_bases_zones_estimate")
            page.get_by_role("button", name="Cancel").click()
            return f"{len(picks)} bases, {n_inputs} zone inputs, {n_rows} estimate rows"
        check("campaign_base_zones_and_eligibility_estimate", campaign_base_zones_and_estimate)

        def campaign_columns_menu():
            page.goto(f"{st.BASE}/campaigns")
            page.get_by_role("button", name="Choose columns").click()
            items = page.get_by_role("menuitemcheckbox")
            expect(items.first).to_be_visible(timeout=10000)
            n = items.count()
            last = items.nth(n - 1)
            last.scroll_into_view_if_needed()
            # Not clipped: the last item is the topmost element at its centre.
            hit = last.evaluate("el => { const r = el.getBoundingClientRect();"
                                " const t = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);"
                                " return !!t && el.contains(t); }")
            assert hit, "last column option is clipped"
            created = page.get_by_role("menuitemcheckbox", name="Created")
            if created.get_attribute("aria-checked") != "true":
                created.click()
            page.keyboard.press("Escape")
            expect(page.get_by_role("columnheader", name="Created")).to_be_visible()
            shot("02d_campaign_columns_menu")
            return f"{n} column options, all reachable; Created column shown"
        check("campaign_columns_menu_and_created_column", campaign_columns_menu)

        def bases_rotation():
            page.goto(f"{st.BASE}/bases")
            cell = page.locator("[data-testid^=rotation-]").first
            expect(cell).to_be_visible(timeout=15000)
            first = cell.inner_text().replace("\n", " ")
            page.get_by_role("button", name="Details").first.click()
            expect(page.get_by_test_id("rotation-panel")).to_be_visible(timeout=10000)
            page.get_by_test_id("rotation-detail-run").click()
            expect(page.get_by_test_id("rotation-detail")).to_be_visible(timeout=60000)
            detail = page.get_by_test_id("rotation-detail").inner_text().replace("\n", " ")[:160]
            shot("02f_bases_rotation")
            return f"{first}; {detail}"
        check("bases_rotation_column_and_detail", bases_rotation)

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
            steps = page.get_by_test_id("run-progress-steps").locator("li")
            expect(steps).to_have_count(11, timeout=10000)
            assert page.locator("[data-testid=run-progress-steps] li[data-state=pending]").count() == 0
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

        def intelligence_modules():
            seen = {}
            for path in ("/templates", "/planner", "/intelligence", "/frequency", "/alerts"):
                errors: list[str] = []
                page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
                page.goto(f"{st.BASE}{path}")
                page.wait_for_load_state("networkidle", timeout=20000)
                body = page.locator("main").inner_text(timeout=15000)
                assert "not available yet" not in body, f"{path}: module reported unavailable"
                assert "Something went wrong" not in body, f"{path}: error state"
                assert not errors, f"{path}: JS error {errors[0][:120]}"
                shot(f"07{path.replace('/', '_')}")
                seen[path] = "ok"
            return seen
        check("intelligence_modules_render", intelligence_modules)

        def intelligence_tabs_and_drill():
            out = {}
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            for mode in ("light", "dark"):
                page.evaluate(f"localStorage.setItem('{THEME_KEY}', '{mode}')")
                for tab, marker in (("overview", "send-definitions"), ("churn", None), ("revenue", "billing-coverage"),
                                    ("dispatch", "send-definitions"), ("messages", None), ("campaigns", None),
                                    ("experiments", None)):
                    page.goto(f"{st.BASE}/intelligence?tab={tab}")
                    page.wait_for_load_state("networkidle", timeout=20000)
                    body = page.locator("main").inner_text(timeout=15000)
                    assert "Something went wrong" not in body, f"{tab}/{mode}: error state"
                    assert "Delivered rate" not in body and "Delivery rate" not in body, f"{tab}: delivery metric shown"
                    if marker:
                        expect(page.get_by_test_id(marker)).to_be_visible(timeout=10000)
                    if mode == "dark":
                        shot(f"10_intel_{tab}_dark")
                    out[f"{tab}/{mode}"] = "ok"
            page.evaluate(f"localStorage.setItem('{THEME_KEY}', 'light')")
            page.goto(f"{st.BASE}/intelligence?tab=campaigns")
            page.wait_for_load_state("networkidle", timeout=20000)
            rows = page.locator("table tbody tr")
            if rows.count() and "No campaign activity" not in rows.first.inner_text():
                rows.first.click()
                drawer = page.get_by_test_id("intel-campaign-drawer")
                expect(drawer.get_by_test_id("intel-campaign-facts")).to_be_visible(timeout=15000)
                expect(drawer.get_by_text("Subscriber movement")).to_be_visible()
                shot("10_intel_campaign_drawer")
                out["drill"] = "ok"
            assert not errors, f"JS error {errors[0][:120]}"
            return out
        check("intelligence_tabs_themes_drill", intelligence_tabs_and_drill)

        def themes_no_flash():
            out = {}
            for mode, scheme, want_dark in (("dark", "light", True), ("light", "dark", False),
                                            ("system", "dark", True), ("system", "light", False)):
                page.emulate_media(color_scheme=scheme)
                page.evaluate(f"localStorage.setItem('{THEME_KEY}', '{mode}')")
                page.goto(f"{st.BASE}/", wait_until="commit")
                # Applied by the inline head script before first paint (before hydration).
                page.wait_for_selector("html[data-theme]", state="attached", timeout=10000)
                dark = page.evaluate("document.documentElement.classList.contains('dark')")
                assert dark == want_dark, f"{mode}/{scheme}: dark={dark}"
                out[f"{mode}/{scheme}"] = "dark" if dark else "light"
            page.emulate_media(color_scheme="light")
            page.evaluate(f"localStorage.setItem('{THEME_KEY}', 'dark')")
            page.goto(f"{st.BASE}/intelligence")
            page.wait_for_load_state("networkidle")
            shot("08_intelligence_dark")
            page.evaluate(f"localStorage.setItem('{THEME_KEY}', 'light')")
            return out
        check("themes_persist_without_flash", themes_no_flash)

        def command_palette_keyboard():
            page.goto(f"{st.BASE}/")
            page.wait_for_load_state("networkidle")
            page.keyboard.press("Control+k")
            dialog = page.get_by_role("dialog")
            expect(dialog).to_be_visible(timeout=5000)
            page.wait_for_function("document.activeElement && document.activeElement.closest('[role=dialog]')",
                                   timeout=5000)  # focus moves into the palette
            page.keyboard.type("planner")
            page.keyboard.press("Enter")
            page.wait_for_url(lambda u: "/planner" in u, timeout=10000)
            return "Ctrl+K, type, Enter -> " + page.url.split("/", 3)[-1]
        check("command_palette_keyboard", command_palette_keyboard)

        def mobile_layout():
            m = browser.new_context(viewport={"width": 390, "height": 844}, ignore_https_errors=True,
                                    storage_state=page.context.storage_state())
            mp = m.new_page()
            out = {}
            for path in ("/", "/campaigns", "/planner", "/intelligence"):
                mp.goto(f"{st.BASE}{path}")
                mp.wait_for_load_state("networkidle", timeout=20000)
                overflow = mp.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                assert overflow <= 1, f"{path}: horizontal overflow {overflow}px"
                out[path] = "ok"
            mp.screenshot(path=str(OUT / "09_mobile_intelligence.png"), full_page=True)
            m.close()
            return out
        check("mobile_no_horizontal_overflow", mobile_layout)
        browser.close()

    passed = sum(r["PASS"] for r in RESULTS)
    (OUT / "browser_check.json").write_text(json.dumps({"at": time.time(), "campaign_id": campaign_id,
                                                         "run_id": run_id, "results": RESULTS}, indent=1))
    print(f"{passed}/{len(RESULTS)} browser checks passed")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
