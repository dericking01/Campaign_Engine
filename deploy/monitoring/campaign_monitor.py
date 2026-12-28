#!/usr/bin/env python3
"""Campaign Engine e-mail monitor (host side, run by cron every 2 minutes).

Sources, in one pass:
  * the engine's own alert evaluation (app.scripts.alert_snapshot, run in
    the backend container) - workers, Redis, projection freshness, stalled
    runs, failure / ambiguous rates, Kafka lag, outbox backlog, TPS ceiling,
    dispatch outside campaign hours, campaign-schema storage;
  * host checks the engine cannot report about itself - API health through
    nginx, the evaluation itself (DB / container reachable), Kafka container
    health, Kannel ports reachable.

E-mail rules: ordinary incidents must be seen on 2 consecutive runs; safety
violations (TPS ceiling, dispatch outside hours) are sent at once. One e-mail
per new incident set (related incidents consolidated), no repeats while
unchanged (only a severity escalation re-notifies), one recovery e-mail when
an incident has been clear for 2 consecutive runs. State survives restarts.
Credentials come from the existing AfyaCall alert mailer config and are
never logged; MSISDNs are redacted.

Usage: campaign_monitor.py [--test-email] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import smtplib
import socket
import ssl
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path

RECIPIENT = os.environ.get("CAMPAIGN_MONITOR_TO", "dericking01@afyacall.co.tz")
MAIL_ENV = Path(os.environ.get("CAMPAIGN_MONITOR_MAIL_ENV", "/root/cronjob/emails/.env"))
STATE = Path(os.environ.get("CAMPAIGN_MONITOR_STATE", "/var/lib/campaign-engine-monitor/state.json"))
LOG = Path(os.environ.get("CAMPAIGN_MONITOR_LOG", "/var/log/campaign-engine-monitor.log"))
LOG_MAX_BYTES = 1_000_000
HEALTH_URL = os.environ.get("CAMPAIGN_MONITOR_HEALTH_URL", "https://127.0.0.1:5674/api/v1/health")
API_HOST = "simba.afyacall.co.tz"
CONTAINERS = ("campaign-engine-backend-api-1", "campaign-engine-worker-rotation-1")
KAFKA_CONTAINER = "campaign-engine-kafka-1"
KANNEL = [("192.168.1.10", p) for p in (6016, 6017, 6018)]
PERSIST_RUNS = 2
CLEAR_RUNS = 2
_MSISDN = re.compile(r"\b255\d{9}\b")
_SECRET = re.compile(r"(?i)(password|passwd|secret|token)=[^&\s]+")


def log(msg: str) -> None:
    try:
        if LOG.exists() and LOG.stat().st_size > LOG_MAX_BYTES:
            LOG.replace(LOG.with_suffix(".log.1"))
        with LOG.open("a") as fh:
            fh.write(f"{datetime.now(timezone.utc).isoformat()} {redact(msg)}\n")
    except OSError:
        pass


def redact(s: str) -> str:
    return _SECRET.sub(r"\1=***", _MSISDN.sub("255*********", s))


# ---------------------------------------------------------------- checks
def engine_alerts() -> tuple[list[dict], str | None]:
    last = "no container reachable"
    for c in CONTAINERS:
        try:
            p = subprocess.run(["docker", "exec", "-w", "/app", "-e", "PYTHONPATH=/app", c, "/opt/venv/bin/python",
                                "-m", "app.scripts.alert_snapshot"], capture_output=True, text=True, timeout=90)
        except (subprocess.TimeoutExpired, OSError) as exc:
            last = type(exc).__name__
            continue
        if p.returncode == 0:
            for line in reversed(p.stdout.strip().splitlines()):
                if line.startswith('{"ok"'):
                    return json.loads(line)["alerts"], None
        last = (p.stderr.strip().splitlines() or ["exit %d" % p.returncode])[-1][-200:]
    return [], last


def host_checks() -> list[dict]:
    out = []
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # local loopback check of our own nginx
        req = urllib.request.Request(HEALTH_URL, headers={"Host": API_HOST})
        with urllib.request.urlopen(req, timeout=10, context=ctx) as r:
            if r.status != 200:
                raise RuntimeError(f"HTTP {r.status}")
    except Exception as exc:  # noqa: BLE001
        out.append({"key": "api_unavailable", "severity": "CRITICAL",
                    "summary": f"Campaign Engine API health check failed ({type(exc).__name__})"})
    try:
        h = subprocess.run(["docker", "inspect", "-f", "{{.State.Health.Status}}", KAFKA_CONTAINER],
                           capture_output=True, text=True, timeout=15).stdout.strip()
        if h != "healthy":
            out.append({"key": "dependency_unavailable:kafka", "severity": "CRITICAL",
                        "summary": f"Kafka container not healthy ({h or 'missing'})"})
    except Exception as exc:  # noqa: BLE001
        out.append({"key": "dependency_unavailable:kafka", "severity": "CRITICAL",
                    "summary": f"Kafka health unknown ({type(exc).__name__})"})
    down = []
    for host, port in KANNEL:
        try:
            socket.create_connection((host, port), timeout=5).close()
        except OSError:
            down.append(port)
    if down:
        out.append({"key": "dependency_unavailable:kannel", "severity": "CRITICAL",
                    "summary": f"Kannel unreachable on port(s) {down}"})
    return out


# ---------------------------------------------------------------- e-mail
def mail_config() -> dict:
    cfg = {}
    for line in MAIL_ENV.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip().strip('"').strip("'")
    return cfg


def send(subject: str, body: str) -> bool:
    cfg = mail_config()
    host, port = cfg["MAIL_HOST"], int(cfg.get("MAIL_PORT") or 465)
    enc = (cfg.get("MAIL_ENCRYPTION") or "").lower()
    msg = EmailMessage()
    msg["Subject"] = redact(subject)
    msg["From"] = f'{cfg.get("MAIL_SENDER_NAME") or "AfyaCall Monitoring"} <{cfg["MAIL_USERNAME"]}>'
    msg["To"] = RECIPIENT
    msg.set_content(redact(body))
    try:
        if enc in ("ssl", "smtps") or port == 465:
            s = smtplib.SMTP_SSL(host, port, timeout=30, context=ssl.create_default_context())
        else:
            s = smtplib.SMTP(host, port, timeout=30)
            if enc in ("tls", "starttls"):
                s.starttls(context=ssl.create_default_context())
        with s:
            s.login(cfg["MAIL_USERNAME"], cfg["MAIL_PASSWORD"])
            s.send_message(msg)
        log(f"mail sent: {subject}")
        return True
    except Exception as exc:  # noqa: BLE001 - retried on the next run (state not advanced)
        log(f"mail FAILED ({type(exc).__name__}): {subject}")
        return False


# ---------------------------------------------------------------- state
def load_state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {"incidents": {}}


def save_state(st: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1))
    tmp.replace(STATE)


RANK = {"INFO": 0, "WARNING": 1, "CRITICAL": 2}


def run(dry: bool) -> int:
    alerts, err = engine_alerts()
    if err is not None:
        alerts = [{"key": "engine_evaluation_unavailable", "severity": "CRITICAL",
                   "summary": f"Engine alert evaluation unavailable (database or containers): {err}"}]
    current = {a["key"]: a for a in alerts + host_checks()}
    st = load_state()
    inc = st["incidents"]
    now = datetime.now(timezone.utc).isoformat()

    to_fire, to_recover = [], []
    for key, a in current.items():
        i = inc.setdefault(key, {"seen": 0, "clear": 0, "notified": None, "severity": a["severity"]})
        i.update(seen=i["seen"] + 1, clear=0, summary=a["summary"], last_seen=now)
        escalated = i["notified"] and RANK.get(a["severity"], 0) > RANK.get(i["severity"], 0)
        i["severity"] = a["severity"]
        due = a.get("immediate") or i["seen"] >= PERSIST_RUNS
        if (not i["notified"] and due) or escalated:
            to_fire.append(key)
    for key in list(inc):
        if key in current:
            continue
        i = inc[key]
        i["clear"] += 1
        if not i["notified"]:
            del inc[key]  # never e-mailed: drop silently (transient)
        elif i["clear"] >= CLEAR_RUNS:
            to_recover.append(key)

    if to_fire:
        lines = [f"[{inc[k]['severity']}] {inc[k]['summary']}  (key {k})" for k in to_fire]
        subj = (f"[Campaign Engine] {'CRITICAL' if any(inc[k]['severity'] == 'CRITICAL' for k in to_fire) else 'WARNING'}"
                f": {inc[to_fire[0]]['summary'][:80]}" + (f" (+{len(to_fire) - 1} more)" if len(to_fire) > 1 else ""))
        body = ("Campaign Engine operational incident(s):\n\n" + "\n".join(lines) +
                "\n\nOpen incidents now:\n" + "\n".join(f"- {v['summary']}" for v in current.values()) +
                "\n\nPortal: https://simba.afyacall.co.tz:5674 (Dashboard / Settings -> Operations).\n"
                "Emergency stop: Settings -> Operations -> Customer dispatch: Disable.\n"
                "You will get one recovery e-mail when this clears; no repeats while unchanged.")
        if dry or send(subj, body):
            for k in to_fire:
                inc[k]["notified"] = now
    if to_recover:
        lines = [f"- {inc[k]['summary']} (since {inc[k]['notified']})" for k in to_recover]
        if dry or send(f"[Campaign Engine] RECOVERED: {inc[to_recover[0]]['summary'][:80]}"
                       + (f" (+{len(to_recover) - 1} more)" if len(to_recover) > 1 else ""),
                       "Resolved:\n" + "\n".join(lines)):
            for k in to_recover:
                del inc[k]
    save_state(st)
    log(f"run: open={sorted(current)} fired={to_fire} recovered={to_recover}" + (" (dry-run)" if dry else ""))
    if dry:
        print(json.dumps({"open": current, "fire": to_fire, "recover": to_recover}, default=str, indent=1))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test-email", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.test_email:
        ok = send("[Campaign Engine] Test notification - monitor installed",
                  "This is a single controlled test of the Campaign Engine e-mail monitor.\n"
                  "No action needed. Real alerts are sent only for actionable incidents.")
        print("test e-mail", "sent" if ok else "FAILED")
        return 0 if ok else 1
    return run(a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
