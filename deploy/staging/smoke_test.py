#!/usr/bin/env python3
"""Phase 1 staging smoke tests (synthetic data + mock Kannel only).

Runs from the host against the loopback-only staging endpoint
(http://127.0.0.1:5675). Test OTPs are read from the mock gateway's admin API
(X-Mock-Admin-Token) - the application's own authentication flow is exercised
unchanged, never bypassed. Prints one line per check and writes a JSON result
file; never prints passwords, tokens or OTP codes.

    python3 deploy/staging/smoke_test.py [--results out.json] [--only a,b]
"""

from __future__ import annotations

import argparse
import json
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = "http://127.0.0.1:5675"
ENV = {}
for line in (ROOT / ".env.staging").read_text().splitlines():
    k, s, v = line.partition("=")
    if s and not k.startswith("#"):
        ENV[k.strip()] = v.strip()

RESULTS: list[dict] = []
CTX: dict = {}


def http(method, path, body=None, token=None, form=False, files=None, timeout=60):
    headers = {}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if files:
        boundary = uuid.uuid4().hex
        parts = []
        for k, v in (body or {}).items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        for k, (fname, content) in files.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{fname}"\r\n'
                         f"Content-Type: text/csv\r\n\r\n".encode() + content + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        data = b"".join(parts)
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    elif form:
        data = urllib.parse.urlencode(body).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw and r.headers.get_content_type() == "application/json" else raw)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw[:300]


def mock(method, path, body=None):
    req = urllib.request.Request(
        BASE + "/__mock-kannel" + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"X-Mock-Admin-Token": ENV["MOCK_ADMIN_TOKEN"], "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def otp_for(msisdn, after_id=0, wait=15):
    deadline = time.time() + wait
    while time.time() < deadline:
        st, o = mock("GET", f"/admin/otp?to={msisdn}")
        if st == 200 and o["message_id"] > after_id:
            return o["code"], o["message_id"]
        time.sleep(0.5)
    raise AssertionError(f"no new OTP for {msisdn[:6]}xxxxxx in mock")


def last_mock_id():
    st, rows = mock("GET", "/admin/messages?limit=1")
    return rows[0]["id"] if rows else 0


def check(name, expected):
    def deco(fn):
        def run():
            t = time.time()
            try:
                evidence = fn()
                status = "PASS"
            except AssertionError as e:
                evidence, status = str(e), "FAIL"
            except Exception as e:  # noqa: BLE001
                evidence, status = f"{type(e).__name__}: {e}", "FAIL"
            RESULTS.append({"test": name, "expected": expected, "status": status,
                            "evidence": evidence, "seconds": round(time.time() - t, 1)})
            print(f"[{status}] {name}: {str(evidence)[:300]}", flush=True)
        run.__name__ = fn.__name__
        return run
    return deco


def login(identifier, password):
    before = last_mock_id()
    st, r = http("POST", "/api/v1/auth/login", {"username": identifier, "password": password}, form=True)
    assert st == 200, f"login HTTP {st}: {r}"
    if r.get("requires_otp"):
        phone = CTX.get("phones", {}).get(identifier, ENV["SUPER_PHONE"])
        code, _ = otp_for(phone, before)
        st, r2 = http("POST", "/api/v1/auth/login/verify-otp", {"pending_token": r["pending_token"], "code": code})
        assert st == 200 and r2.get("access_token"), f"verify-otp HTTP {st}: {r2}"
        return r2["access_token"], True
    return r["access_token"], False


def wait_for(fn, desc, timeout=180, every=2):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        ok, last = fn()
        if ok:
            return last
        time.sleep(every)
    raise AssertionError(f"timeout waiting for {desc}; last={last}")


# ---------------------------------------------------------------- tests

@check("portal_access", "frontend /login and API health reachable via staging nginx (loopback)")
def t_portal():
    st1, _ = http("GET", "/login")
    st2, h = http("GET", "/api/v1/health")
    st3, rd = http("GET", "/api/v1/ready")
    assert st1 == 200 and st2 == 200, (st1, st2)
    return f"/login {st1}, /api/v1/health {st2} {h}, /api/v1/ready {st3} {rd}"


@check("login_sms_2fa", "password login returns pending_token; OTP delivered to mock; verify-otp issues JWT")
def t_login():
    CTX["admin_token"], used_otp = login(ENV["SUPER_EMAIL"], ENV["SUPER_PASSWORD"])
    assert used_otp, "2FA was not requested for super admin"
    st, me = http("GET", "/api/v1/auth/me", token=CTX["admin_token"])
    assert st == 200, me
    return f"2FA via mock OTP ok; /auth/me role={me.get('role')} 2fa={me.get('two_factor_enabled')}"


@check("wrong_otp_rejected", "an incorrect OTP is rejected (auth not weakened)")
def t_wrong_otp():
    st, r = http("POST", "/api/v1/auth/login", {"username": ENV["SUPER_EMAIL"], "password": ENV["SUPER_PASSWORD"]},
                 form=True)
    st2, r2 = http("POST", "/api/v1/auth/login/verify-otp", {"pending_token": r["pending_token"], "code": "000000"})
    assert st2 in (400, 401, 403), f"wrong OTP accepted? HTTP {st2}"
    return f"wrong OTP -> HTTP {st2}"


@check("password_recovery", "forgot-password OTP via mock, reset, login with new password")
def t_recovery():
    before = last_mock_id()
    st, r = http("POST", "/api/v1/auth/forgot-password/request", {"identifier": ENV["SUPER_EMAIL"]})
    assert st == 200 and r.get("pending_token"), f"request HTTP {st}: {r}"
    code, mid = otp_for(ENV["SUPER_PHONE"], before)
    st, msg = mock("GET", f"/admin/messages?to={ENV['SUPER_PHONE']}&limit=1")
    new_pw = "Stg-" + secrets.token_urlsafe(12)
    st, r2 = http("POST", "/api/v1/auth/forgot-password/reset",
                  {"pending_token": r["pending_token"], "code": code, "new_password": new_pw})
    assert st == 200, f"reset HTTP {st}: {r2}"
    # persist the rotated staging admin password FIRST, so a later failure
    # in this test can never leave the staging admin with an unknown password
    p = ROOT / ".env.staging"
    p.write_text("\n".join(
        (f"SUPER_PASSWORD={new_pw}" if ln.startswith("SUPER_PASSWORD=") else ln)
        for ln in p.read_text().splitlines()) + "\n")
    ENV["SUPER_PASSWORD"] = new_pw
    tok, _ = login(ENV["SUPER_EMAIL"], new_pw)
    CTX["admin_token"] = tok
    text = msg[0]["text"] if msg else ""
    return f"reset OTP via mock, reset ok, re-login with new password ok (recovery SMS len={len(text)})"


@check("users_roles", "list roles; create OPERATOR-type user; welcome SMS (mock) carries PORTAL_URL; user can log in")
def t_users():
    st, roles = http("GET", "/api/v1/roles", token=CTX["admin_token"])
    assert st == 200 and roles, roles
    codes = [r["code"] for r in roles]
    role = next((c for c in codes if c != "SUPER_ADMIN"), codes[0])
    phone = "255799999%03d" % (secrets.randbelow(900) + 100)
    email = f"stg-user-{phone[-3:]}@staging.invalid"
    before = last_mock_id()
    st, u = http("POST", "/api/v1/users", {"email": email, "phone": phone, "role": role, "full_name": "Staging User"},
                 token=CTX["admin_token"])
    assert st in (200, 201), f"create user HTTP {st}: {u}"
    def welcome():
        stm, rows = mock("GET", f"/admin/messages?to={phone}&limit=5")
        rows = [r for r in rows if r["id"] > before]
        return bool(rows), rows
    rows = wait_for(welcome, "welcome SMS", timeout=20, every=1)
    text = rows[0]["text"]
    assert ENV["PORTAL_URL"] in text, "welcome SMS lacks PORTAL_URL"
    temp_pw = text.split(" / ")[1].split(".")[0].strip() if " / " in text else None
    assert temp_pw, "could not parse temp password from mock welcome SMS"
    CTX.setdefault("phones", {})[email] = phone
    utok, used_otp = login(email, temp_pw)
    st, me = http("GET", "/api/v1/auth/me", token=utok)
    st2, _ = http("GET", "/api/v1/users", token=utok)
    return (f"roles={codes}; created user role={role}; welcome SMS has PORTAL_URL; user login ok (2FA={used_otp}); "
            f"user GET /users -> HTTP {st2} (permission enforcement)")


def _import_from_drop(filename, kind, approve_body):
    tok = CTX["admin_token"]
    st, scan = http("GET", "/api/v1/imports/drop-path/scan", token=tok)
    assert st == 200, scan
    st, imp = http("POST", "/api/v1/imports/drop-path/create", {"filename": filename, "import_kind": kind}, token=tok)
    if st == 409 and "import #" in str(imp):  # duplicate-file guard: reuse the earlier import
        import re
        iid = int(re.search(r"import #(\d+)", str(imp)).group(1))
    else:
        assert st in (200, 201, 202), f"create HTTP {st}: {imp}"
        iid = imp["id"]

    def staged():
        s, lst = http("GET", "/api/v1/imports", token=tok)
        it = next((x for x in (lst if isinstance(lst, list) else lst.get("items", [])) if x["id"] == iid), {})
        return it.get("status") in ("PREVIEW_READY", "READY", "FAILED", "REJECTED"), it
    it = wait_for(staged, f"{filename} PREVIEW_READY")
    assert it["status"] in ("PREVIEW_READY", "READY"), it
    if it["status"] == "PREVIEW_READY":
        st, ap = http("POST", f"/api/v1/imports/{iid}/approve", approve_body, token=tok)
        assert st in (200, 202), f"approve HTTP {st}: {ap}"

    def ready():
        s, lst = http("GET", "/api/v1/imports", token=tok)
        it = next((x for x in (lst if isinstance(lst, list) else lst.get("items", [])) if x["id"] == iid), {})
        return it.get("status") in ("READY", "FAILED"), it
    it = wait_for(ready, f"{filename} READY")
    assert it["status"] == "READY", it
    return it


@check("base_import", "server-drop base import: stage -> PREVIEW_READY -> approve -> READY; malformed rows isolated")
def t_base():
    it = _import_from_drop("base_main.csv", "BASE", {"new_base_name": "STG Synthetic Main"})
    st, bases = http("GET", "/api/v1/bases", token=CTX["admin_token"])
    b = next(x for x in bases if x["name"] == "STG Synthetic Main")
    CTX["base_id"] = b["id"]
    it2 = _import_from_drop("base_small.csv", "BASE", {"new_base_name": "STG Synthetic Small"})
    return (f"main: total={it.get('total_rows')} valid={it.get('valid_rows')} invalid={it.get('invalid_rows')}; "
            f"small(3 malformed): total={it2.get('total_rows')} valid={it2.get('valid_rows')} "
            f"invalid={it2.get('invalid_rows')}; base_id={b['id']}")


@check("dnd_import", "DND import commits a DND list")
def t_dnd():
    it = _import_from_drop("dnd_list.csv", "DND", {"dnd_list_name": "STG DND"})
    st, lists = http("GET", "/api/v1/dnd/lists", token=CTX["admin_token"])
    d = next(x for x in lists if x["name"] == "STG DND")
    CTX["dnd_id"] = d["id"]
    return f"DND valid={it.get('valid_rows')}; dnd_list_id={d['id']}"


@check("subscriber_sync", "sync from (synthetic) subscription.subscribers upserts the distinct active MSISDNs")
def t_sync():
    st, r = http("POST", "/api/v1/subscriptions/sync", {"product_code": "AFYACALL_SUBSCRIBER"},
                 token=CTX["admin_token"], timeout=120)
    assert st == 200, f"HTTP {st}: {r}"
    # Phase 2: 'upserted' counts rows that changed (0 on a repeat sync);
    # 'subscribed' is the projection's total active subscribers.
    assert r.get("subscribed") == 1750, f"expected 1750 distinct active subscribers, got {r}"
    return f"{r}"


@check("campaign_create", "campaign with zone allocations, DND list and subscriber exclusion is created")
def t_campaign():
    st, zones = http("GET", "/api/v1/system/zones", token=CTX["admin_token"])
    assert st == 200 and zones, f"zones HTTP {st}: {zones}"
    codes = [z["code"] for z in zones][:4]
    alloc = [{"zone_code": c, "allocation_value": 25} for c in codes]
    body = {"name": f"STG smoke {int(time.time())}", "channels": ["SMS"], "base_id": CTX["base_id"],
            "zone_allocations": alloc, "zone_quota_mode": "PERCENT", "daily_target": 40,
            "product_exclusion_codes": ["AFYACALL_SUBSCRIBER"], "dnd_list_id": CTX["dnd_id"],
            "message_template": "STAGING test message - synthetic", "cooldown_days": 7}
    st, c = http("POST", "/api/v1/campaigns", body, token=CTX["admin_token"])
    assert st in (200, 201), f"HTTP {st}: {c}"
    CTX["campaign_id"] = c["id"]
    st, ap = http("POST", f"/api/v1/campaigns/{c['id']}/approve", {"note": "smoke test", "automation_enabled": False},
                  token=CTX["admin_token"])
    assert st == 200, f"approve HTTP {st}: {ap}"
    return f"campaign_id={c['id']} status={c.get('status')} zones={codes}"


@check("audience_and_small_dispatch", "run: audience generated, ~40 SMS dispatched to mock, gateway acceptance recorded")
def t_run():
    tok = CTX["admin_token"]
    before = last_mock_id()
    st, run = http("POST", "/api/v1/campaign-runs", {"campaign_id": CTX["campaign_id"], "run_date": date.today().isoformat()},
                   token=tok)
    assert st in (200, 201), f"create run HTTP {st}: {run}"
    rid = run["id"]
    CTX["run_id"] = rid

    def ready():
        s, r = http("GET", f"/api/v1/campaign-runs/{rid}", token=tok)
        return r.get("status") in ("READY", "FAILED", "COMPLETED", "RUNNING"), r
    r = wait_for(ready, "run READY (audience generated)")
    assert r["status"] != "FAILED", r
    st, members = http("GET", f"/api/v1/audience/runs/{rid}/members?limit=500", token=tok)
    mem = members if isinstance(members, list) else members.get("items", [])
    st, start = http("POST", f"/api/v1/campaign-runs/{rid}/start", token=tok)
    assert st in (200, 202), f"start HTTP {st}: {start}"

    def done():
        s, summ = http("GET", f"/api/v1/messages/runs/{rid}/summary", token=tok)
        s2, r2 = http("GET", f"/api/v1/campaign-runs/{rid}", token=tok)
        pending = sum(v for k, v in (summ.get("by_status") or summ).items()
                      if k in ("CREATED", "QUEUED", "SUBMITTING", "RETRYING") and isinstance(v, int))
        return (r2.get("status") == "COMPLETED") or (pending == 0 and sum(
            v for v in (summ.get("by_status") or summ).values() if isinstance(v, int)) > 0), (r2.get("status"), summ)
    status, summ = wait_for(done, "dispatch to finish", timeout=240, every=3)
    st, stats = mock("GET", "/admin/stats")
    st, msgs = mock("GET", "/admin/messages?limit=500")
    run_msgs = [m for m in msgs if m["id"] > before]
    repeats = sum(1 for m in run_msgs if m.get("duplicate_of"))
    # same text to the same recipient as an earlier run = re-contact inside the 7-day cooldown
    assert repeats == 0, f"{repeats} recipients re-messaged with identical text (cooldown/rotation not honoured)"
    excl_overlap = None
    CTX["run_status"] = status
    return (f"run {rid}: final status={status}; audience members(page)={len(mem)}; "
            f"message summary={summ}; mock received {len(run_msgs)} submissions for this run, "
            f"repeat (to,text) acceptances in this run={sum(1 for m in run_msgs if m.get('duplicate_of'))} "
            f"(mock lifetime {stats['duplicates']}); synthetic 255799 prefix only="
            f"{all(m['to'].startswith('255799') for m in run_msgs)}")


@check("exclusions_honoured", "no dispatched recipient is in the DND list or an active subscriber")
def t_excl():
    dnd = set(l.strip() for l in (Path("/data/campaign-staging/incoming/dnd_list.csv").read_text().splitlines()[1:]))
    st, msgs = mock("GET", "/admin/messages?limit=1000")
    sent = {m["to"] for m in msgs if m["text"].startswith("STAGING test message")}
    subs = set()
    sql = (ROOT / "deploy/staging/fixtures/out/external_fixtures.sql").read_text()
    import re
    for m in re.finditer(r"\(\d+,'(255799\d{6})','921465_P0", sql):
        subs.add(m.group(1))
    bad_dnd, bad_sub = sent & dnd, sent & subs
    assert sent, "no campaign messages captured"
    assert not bad_dnd and not bad_sub, f"DND leaked={len(bad_dnd)} subscribers leaked={len(bad_sub)}"
    return f"{len(sent)} recipients; 0 DND, 0 active subscribers"


@check("reporting", "run analytics + message summary + campaign summary endpoints return data")
def t_reporting():
    tok = CTX["admin_token"]
    rid, cid = CTX.get("run_id", 1), CTX.get("campaign_id", 1)
    st1, a = http("GET", f"/api/v1/analytics/runs/{rid}?refresh=true", token=tok, timeout=120)
    st2, s = http("GET", f"/api/v1/messages/runs/{rid}/summary", token=tok)
    st3, c = http("GET", f"/api/v1/analytics/campaigns/{cid}/summary", token=tok)
    st4, audit = http("GET", "/api/v1/audit", token=tok)
    assert st1 == 200 and st2 == 200 and st3 == 200, (st1, st2, st3)
    return f"analytics HTTP {st1} keys={list(a)[:8] if isinstance(a, dict) else type(a)}; summary {st2}; campaign {st3}; audit {st4}"


TESTS = [t_portal, t_login, t_wrong_otp, t_recovery, t_users, t_base, t_dnd, t_sync, t_campaign, t_run, t_excl,
         t_reporting]


def reset_auth_throttle():
    """Each run legitimately sends the staging admin ~3 OTPs, so back-to-back
    runs would trip the (unchanged) 5-per-15-minutes OTP limit. Clearing the
    staging Redis throttle counters is equivalent to waiting out the window;
    the limits themselves are never changed for tests."""
    keys = subprocess.run(
        ["docker", "exec", "campaign-engine-staging-redis-1", "redis-cli", "--scan", "--pattern", "auth:rl:*"],
        capture_output=True, text=True, check=True).stdout.split()
    if keys:
        subprocess.run(["docker", "exec", "campaign-engine-staging-redis-1", "redis-cli", "DEL", *keys],
                       capture_output=True, check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default=str(ROOT / "deploy/staging/fixtures/out/smoke_results.json"))
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    only = set(filter(None, a.only.split(",")))
    reset_auth_throttle()
    for t in TESTS:
        if not only or t.__name__ in only:
            t()
    Path(a.results).write_text(json.dumps(RESULTS, indent=1))
    fails = [r for r in RESULTS if r["status"] != "PASS"]
    print(f"\n{len(RESULTS) - len(fails)}/{len(RESULTS)} PASS -> {a.results}")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
