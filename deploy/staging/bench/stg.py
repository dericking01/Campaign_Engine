"""Shared staging client for Phase 2 bench / fault-injection scripts.

Reuses deploy/staging/smoke_test.py's HTTP + mock helpers and its real
(2FA via the mock gateway) login flow - authentication is exercised, never
bypassed. Also offers psql/docker helpers that only ever target the
campaign-engine-staging compose project. Never prints secrets or MSISDNs.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import smoke_test as st  # noqa: E402

ROOT = st.ROOT
ENV = st.ENV
http = st.http
mock = st.mock
PROJECT = "campaign-engine-staging"
PG = f"{PROJECT}-postgres-1"

_token: str | None = None


TOKEN_CACHE = ROOT / "deploy/staging/fixtures/out/bench/.session_token"  # gitignored, mode 600


def token() -> str:
    """Reuses one portal session across bench processes (each new login
    sends the staging admin an OTP, and the unchanged 5-per-15-minutes OTP
    limit must not be tripped by tooling). Falls back to a real 2FA login
    when the cached session is gone."""
    global _token
    if _token is None and TOKEN_CACHE.exists():
        cached = TOKEN_CACHE.read_text().strip()
        s, _ = http("GET", "/api/v1/auth/me", token=cached)
        if s == 200:
            _token = cached
    if _token is None:
        _token, _ = st.login(ENV["SUPER_EMAIL"], ENV["SUPER_PASSWORD"])
        TOKEN_CACHE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_CACHE.touch(mode=0o600)
        TOKEN_CACHE.write_text(_token)
    return _token


def api(method: str, path: str, body=None, **kw):
    s, r = http(method, path, body, token=token(), **kw)
    if s == 401:  # idle session expired during a long bench - log in again
        global _token
        _token = None
        s, r = http(method, path, body, token=token(), **kw)
    return s, r


def psql(sql: str, *, db: str = "afyacall", timeout: int = 3600) -> list[list[str]]:
    """Runs SQL as the staging superuser inside the staging postgres
    container (never production). Returns rows as lists of strings."""
    out = subprocess.run(
        ["docker", "exec", "-e", f"PGPASSWORD={ENV['STAGING_PG_SUPERUSER_PASSWORD']}", PG,
         "psql", "-U", "postgres", "-d", db, "-AtF", "\t", "-v", "ON_ERROR_STOP=1", "-c", sql],
        capture_output=True, text=True, timeout=timeout,
    )
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip()[-2000:])
    return [ln.split("\t") for ln in out.stdout.splitlines() if ln]


def scalar(sql: str):
    rows = psql(sql)
    return rows[0][0] if rows else None


def compose(*args: str, timeout: int = 600) -> str:
    cmd = ["docker", "compose", "-p", PROJECT, "--env-file", str(ROOT / ".env.staging"),
           "-f", str(ROOT / "docker-compose.staging.yml"), *args]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=ROOT)
    if out.returncode != 0:
        raise RuntimeError(f"compose {' '.join(args)}: {out.stderr.strip()[-1500:]}")
    return out.stdout


def wait_for(fn, desc: str, timeout: float = 600, every: float = 2):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        ok, last = fn()
        if ok:
            return last
        time.sleep(every)
    raise TimeoutError(f"timed out waiting for {desc}: {json.dumps(last, default=str)[:400]}")


def import_from_drop(filename: str, kind: str, approve_body: dict, timeout: float = 7200) -> dict:
    s, imp = api("POST", "/api/v1/imports/drop-path/create", {"filename": filename, "import_kind": kind})
    if s == 409 and "import #" in str(imp):
        import re
        iid = int(re.search(r"import #(\d+)", str(imp)).group(1))
    else:
        assert s in (200, 201, 202), f"create HTTP {s}: {imp}"
        iid = imp["id"]

    def status():
        s, it = api("GET", f"/api/v1/imports/{iid}/preview")
        return it.get("status") in ("PREVIEW_READY", "READY", "FAILED", "REJECTED"), it

    it = wait_for(status, f"import {iid} staged", timeout=timeout, every=5)
    if it["status"] == "PREVIEW_READY":
        s, ap = api("POST", f"/api/v1/imports/{iid}/approve", approve_body)
        assert s in (200, 202), f"approve HTTP {s}: {ap}"

        def ready():
            s, it = api("GET", f"/api/v1/imports/{iid}/preview")
            return it.get("status") in ("READY", "FAILED"), it

        it = wait_for(ready, f"import {iid} READY", timeout=timeout, every=5)
    return it


def approve(campaign_id: int, automation: bool = False) -> None:
    """Approves a campaign's current configuration (staging admin)."""
    s, r = api("POST", f"/api/v1/campaigns/{campaign_id}/approve",
               {"note": "staging bench approval", "automation_enabled": automation})
    assert s == 200, f"approve HTTP {s}: {r}"


def set_switch(key: str, enabled: bool) -> None:
    s, r = api("PUT", f"/api/v1/system/settings/{key}", {"enabled": enabled, "reason": "staging test harness"})
    assert s == 200, f"switch HTTP {s}: {r}"
