"""Staging bench: concurrent preparation, initialisation and fair dispatch.

Run from the host against STAGING only (never production):

    deploy/staging/stagingctl.sh hostpy afyacall ../deploy/staging/bench/fair_dispatch.py <command> [args]

Commands
    setup <members>            base "BENCH FAIR" with <members> synthetic numbers in 4 zones,
                               production channel limits (200 / 200 / 200, global 200 -> 195),
                               sending switched on and the staging clock moved to 09:00 EAT
    clock <HH:MM>              move the staging clock to HH:MM EAT today (test offset)
    campaign <name> <n> <channel>            create + approve a campaign of n customers, print its id
    run <campaign_id> [start]  create a run (audience build); with "start", start it once READY
    start <run_id>             request the start of a READY run
    watch <seconds> <run_id>...  per-run and global sending rate every 10 s (from the database)
    report <run_id>...         preparation / initialisation timings, first send, rates, duplicates,
                               contact-limit check, reconciliation against the mock gateway

The workers, Kafka, Redis and the mock gateway do the real work; this
script only calls the same service functions the API calls. Prints counts
and timings only, never numbers or secrets.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import text

from app.core.db import SessionLocal
from app.redis.client import get_redis
from app.services import campaign_service as cs
from app.services import dispatch_service as ds
from app.services import run_progress as rp
from app.services.settings_service import set_setting

assert os.environ.get("ENVIRONMENT") == "staging" and os.environ["POSTGRES_HOST"].startswith("10.250.250."), \
    "staging only"

ROOT = Path(__file__).resolve().parents[3]
BASE_NAME = os.environ.get("BENCH_BASE", "BENCH FAIR")
PREFIX = os.environ.get("BENCH_PREFIX", "2557")  # synthetic number prefix of that base
ZONES = ["CENTRAL", "LAKE", "NORTHERN", "SOUTH"]
EAT = timezone(timedelta(hours=3))


def env(key: str) -> str:
    for line in (ROOT / ".env.staging").read_text().splitlines():
        k, _, v = line.partition("=")
        if k == key:
            return v
    raise KeyError(key)


def mock_stats() -> dict:
    req = urllib.request.Request(f"http://{os.environ['KANNEL_HOST']}:13080/admin/stats",
                                 headers={"X-Mock-Admin-Token": env("MOCK_ADMIN_TOKEN")})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def q(db, sql, **p):
    return db.execute(text(sql), p)


def set_clock(db, hhmm: str) -> None:
    h, m = (int(x) for x in hhmm.split(":"))
    now = datetime.now(EAT)
    target = now.replace(hour=h, minute=m, second=0, microsecond=0)
    set_setting(db, "automation_clock_offset_seconds", round((target - now).total_seconds()), None)
    db.commit()
    time.sleep(3)  # settings caches (2 s)


def setup(members: int) -> None:
    db = SessionLocal()
    q(db, "UPDATE campaign.channel_configs SET tps_allocation = 200, is_active = true")
    q(db, """INSERT INTO campaign.subscription_sync_status (product_code, last_success_at, last_attempt_at)
             VALUES ('AFYACALL_SUBSCRIBER', now(), now())
             ON CONFLICT (product_code) DO UPDATE SET last_success_at = now()""")
    for z in ZONES:
        q(db, "INSERT INTO campaign.zone_configs (code, label) VALUES (:z, :z) ON CONFLICT (code) DO NOTHING", z=z)
    set_setting(db, "dispatch_enabled", True, None)
    db.commit()
    if q(db, "SELECT 1 FROM campaign.bases WHERE name = :n", n=BASE_NAME).first() is None:
        t = time.monotonic()
        bid = q(db, "INSERT INTO campaign.bases (name) VALUES (:n) RETURNING id", n=BASE_NAME).scalar()
        bv = q(db, """INSERT INTO campaign.base_versions (base_id, member_count, is_current, committed_at)
                      VALUES (:b, :n, true, now()) RETURNING id""", b=bid, n=members).scalar()
        q(db, """INSERT INTO campaign.base_members (base_version_id, customer_msisdn, territory)
                 SELECT :bv, :pfx || lpad(g::text, 8, '0'), (ARRAY['CENTRAL','LAKE','NORTHERN','SOUTH'])[1 + g % 4]
                 FROM generate_series(1, :n) g""", bv=bv, n=members, pfx=PREFIX)
        # Some subscribers and DND, so exclusions do real work.
        q(db, """INSERT INTO campaign.customer_subscription_state (customer_msisdn, product_code, is_subscribed, source)
                 SELECT :pfx || lpad(g::text, 8, '0'), 'AFYACALL_SUBSCRIBER', true, 'BATCH_SYNC'
                 FROM generate_series(1, :n, 20) g ON CONFLICT DO NOTHING""", n=members, pfx=PREFIX)
        lid = q(db, """INSERT INTO campaign.dnd_lists (name, version) VALUES ('bench', 1)
                       ON CONFLICT DO NOTHING RETURNING id""").scalar() or \
            q(db, "SELECT id FROM campaign.dnd_lists WHERE name = 'bench'").scalar()
        q(db, """INSERT INTO campaign.dnd_records (dnd_list_id, customer_msisdn, is_active)
                 SELECT :l, :pfx || lpad(g::text, 8, '0'), true FROM generate_series(7, :n, 50) g
                 ON CONFLICT DO NOTHING""", l=lid, n=members, pfx=PREFIX)
        db.commit()
        q(db, "ANALYZE campaign.base_members")
        q(db, "ANALYZE campaign.customer_subscription_state")
        q(db, "ANALYZE campaign.dnd_records")
        db.commit()
        print(f"base {bid}: {members} members in {time.monotonic() - t:.0f}s")
    set_clock(db, "09:00")
    print("setup done; staging clock at 09:00 EAT")


def campaign(name: str, n: int, channel: str) -> int:
    from app.models.campaigns import Campaign
    db = SessionLocal()
    bid = q(db, "SELECT id FROM campaign.bases WHERE name = :n", n=BASE_NAME).scalar()
    cid = q(db, """INSERT INTO campaign.campaigns (name, channels, base_id, product_exclusion_codes, cooldown_days,
                       zone_quota_mode, status, message_template, include_staff_notifications)
                   VALUES (:n, :ch, :b, ARRAY['AFYACALL_SUBSCRIBER'], 7, 'ABSOLUTE', 'CONFIGURED',
                           :msg, false) RETURNING id""",
            n=name, ch=[channel], b=bid, msg=f"STAGING bench {name}").scalar()
    per = n // len(ZONES)
    for i, z in enumerate(ZONES):
        q(db, """INSERT INTO campaign.campaign_zone_allocations (campaign_id, base_id, zone_code, allocation_value)
                 VALUES (:c, :b, :z, :v)""", c=cid, b=bid, z=z, v=per + (n - per * len(ZONES) if i == 0 else 0))
    db.commit()
    c = db.get(Campaign, cid)
    c.approval_status = "APPROVED"
    c.approved_config_hash = cs.approval_state(db, c)["config_hash"]
    db.commit()
    return cid


def create_run(cid: int, day_offset: int = 0) -> int:
    db = SessionLocal()
    run = cs.create_run_and_request_audience(db, cid, date.today() + timedelta(days=day_offset))
    return run.id


def status(rid: int) -> str:
    db = SessionLocal()
    try:
        return q(db, "SELECT status FROM campaign.campaign_runs WHERE id = :r", r=rid).scalar()
    finally:
        db.close()


def start(rid: int) -> None:
    db = SessionLocal()
    ds.request_run_start(db, rid)
    db.close()


def wait_status(rid: int, want: set[str], timeout: float = 3600) -> str:
    end = time.time() + timeout
    while time.time() < end:
        s = status(rid)
        if s in want:
            return s
        time.sleep(1)
    raise TimeoutError(f"run {rid} not in {want}")


def watch(seconds: float, rids: list[int]) -> None:
    db = SessionLocal()
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(10)
        rows = q(db, """SELECT campaign_run_id, count(*) FROM campaign.messages
                        WHERE campaign_run_id = ANY(:r) AND status = 'SENT' AND updated_at > now() - interval '10 s'
                        GROUP BY 1""", r=rids).all()
        db.rollback()
        per = {r: 0 for r in rids}
        per.update({r[0]: r[1] for r in rows})
        tot = sum(per.values())
        print(time.strftime("%H:%M:%S"), " ".join(f"run{r}={per[r] / 10:.0f}tps" for r in rids),
              f"total={tot / 10:.0f}tps", flush=True)


def report(rids: list[int]) -> dict:
    db = SessionLocal()
    out = {}
    for rid in rids:
        steps = (rp._load(get_redis(), rid) or {}).get("steps", {})

        def dur(*keys):
            s = [steps[k] for k in keys if k in steps and steps[k].get("started_at")]
            if not s:
                return None
            st = min(x["started_at"] for x in s)
            en = max((x.get("ended_at") or x["started_at"]) for x in s)
            return round(en - st, 1)

        req = (steps.get("waiting_start") or {}).get("start_requested_at")
        mat = (steps.get("materialize") or {}).get("started_at")
        r = q(db, """SELECT r.status, r.created_at, r.started_at, r.completed_at,
                            (SELECT total_eligible FROM campaign.audience_snapshots s WHERE s.campaign_run_id = r.id)
                              AS audience,
                            (SELECT min(a.attempted_at) FROM campaign.message_attempts a
                              WHERE a.campaign_run_id = r.id) AS first_send,
                            (SELECT max(a.attempted_at) FROM campaign.message_attempts a
                              WHERE a.campaign_run_id = r.id) AS last_send
                     FROM campaign.campaign_runs r WHERE r.id = :r""", r=rid).mappings().one()
        counts = dict(q(db, "SELECT status, count(*) FROM campaign.messages WHERE campaign_run_id = :r GROUP BY 1",
                        r=rid).all())
        dup = q(db, """SELECT count(*) FROM (SELECT message_id FROM campaign.message_attempts
                       WHERE campaign_run_id = :r AND outcome = 'SENT' GROUP BY message_id HAVING count(*) > 1) x""",
                r=rid).scalar()
        secs = None
        if r["first_send"] and r["last_send"]:
            secs = (r["last_send"] - r["first_send"]).total_seconds()
        out[rid] = {
            "status": r["status"], "audience": r["audience"],
            "prepare_s": dur("freshness", "breakdown", "select", "snapshot"),
            "init_s": (steps.get("sending") or {}).get("init_seconds"),
            "worker_wait_s": round(mat - req, 1) if mat and req else None,
            "first_send_after_running_s": round((r["first_send"] - r["started_at"]).total_seconds(), 1)
            if r["first_send"] and r["started_at"] else None,
            "avg_tps": round(counts.get("SENT", 0) / secs, 1) if secs else None,
            "counts": counts, "duplicate_sends": dup,
        }
    over_cap = q(db, """SELECT count(*) FROM (SELECT customer_msisdn FROM campaign.message_attempts a
                        JOIN campaign.messages m ON m.id = a.message_id AND m.campaign_run_id = a.campaign_run_id
                        WHERE a.outcome = 'SENT' AND a.attempted_at > now() - interval '7 days'
                        GROUP BY customer_msisdn HAVING count(*) > 2) x""").scalar()
    stats = mock_stats()
    out["_global"] = {"msisdns_over_2_in_7_days": over_cap,
                      "mock": {k: v for k, v in stats.items() if k not in ("scenario", "latency", "keepalive")}}
    print(json.dumps(out, default=str, indent=1))
    return out


def main() -> None:
    cmd, *a = sys.argv[1:]
    if cmd == "setup":
        setup(int(a[0]))
    elif cmd == "clock":
        set_clock(SessionLocal(), a[0])
    elif cmd == "campaign":
        print(campaign(a[0], int(a[1]), a[2]))
    elif cmd == "run":
        rid = create_run(int(a[0]), int(a[2]) if len(a) > 2 else 0)
        print(rid, flush=True)
        if len(a) > 1 and a[1] == "start":
            wait_status(rid, {"READY"})
            start(rid)
    elif cmd == "start":
        start(int(a[0]))
    elif cmd == "watch":
        watch(float(a[0]), [int(x) for x in a[1:]])
    elif cmd == "report":
        report([int(x) for x in a])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
