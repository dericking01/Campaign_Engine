#!/usr/bin/env python3
"""Reproducible synthetic fixtures for the isolated staging environment.

Everything here is generated from a fixed seed: no production row, MSISDN or
name is ever read. MSISDNs use the synthetic block 255799000000-255799999999
so a staging number is recognisable at a glance.

Outputs (into --out, default ./out):
  external_fixtures.sql   subscription.subscribers / chat.chat_history /
                          provider.provider_appearances / provider_impressions rows
                          (tables are created, with production's column shapes, by
                          deploy/staging/postgres-init/01-external-schemas.sh)
  campaign_fixtures.sql   campaign.zone_configs (no zone API exists yet)
  base_<name>.csv         synthetic customer base files (drop-directory format)
  dnd_list.csv            synthetic DND list (subset of the base)
  manifest.json           counts + sha256 of every output, for reproducibility checks

    python3 generate_fixtures.py --seed 20261214 --base-size 5000 --out ./out
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
from datetime import date, datetime, timedelta
from pathlib import Path

PREFIX = "255799"
ZONES = [
    ("DAR", "Dar es Salaam"), ("COAST", "Coast"), ("LAKE", "Lake"), ("NORTH", "Northern"),
    ("SOUTH", "Southern"), ("CENTRAL", "Central"), ("WEST", "Western"), ("ZNZ", "Zanzibar"),
]
REGIONS = ["R1", "R2", "R3", "R4"]
ARPU = ["LOW", "MEDIUM", "HIGH"]
PLANS = ["921465_P01", "921465_P02", "921465_P03"]  # IVR / SMS Tips / Doctor (codes as in prod plans)


def msisdn(i: int) -> str:
    return f"{PREFIX}{i:06d}"


def sql_str(s: str | None) -> str:
    return "NULL" if s is None else "'" + s.replace("'", "''") + "'"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=20261214)
    ap.add_argument("--base-size", type=int, default=5000)
    ap.add_argument("--active-ratio", type=float, default=0.35, help="share of the base that is subscribed")
    ap.add_argument("--out", default="out")
    ap.add_argument("--today", default="2026-12-14", help="fixed 'today' so output is date-independent")
    a = ap.parse_args()

    rnd = random.Random(a.seed)
    today = date.fromisoformat(a.today)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    n = a.base_size

    people = []
    for i in range(1, n + 1):
        zone = rnd.choices(ZONES, weights=[30, 8, 18, 12, 9, 10, 8, 5])[0][0]
        people.append({
            "msisdn": msisdn(i), "zone": zone, "region": rnd.choice(REGIONS),
            "gender": rnd.choice("MF"), "age": rnd.randint(18, 75), "arpu": rnd.choice(ARPU),
        })

    # --- base files: one main base, one small base with a few malformed rows ---
    def write_base(name: str, rows: list[dict], malformed: int = 0) -> Path:
        p = out / f"base_{name}.csv"
        with p.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["MSISDN", "TERRITORY", "COMMERCIAL_REGION", "GENDER", "AGE", "ARPU_SEGMENT"])
            for r in rows:
                w.writerow([r["msisdn"], r["zone"], r["region"], r["gender"], r["age"], r["arpu"]])
            for k in range(malformed):
                w.writerow([f"12345{k}", "DAR", "R1", "M", "x", "LOW"])  # invalid MSISDN / age
        return p

    write_base("main", people)
    write_base("small", people[:200], malformed=3)

    # --- DND: 2% of base ---
    dnd = sorted(rnd.sample(range(n), max(1, n // 50)))
    with (out / "dnd_list.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["MSISDN"])
        for i in dnd:
            w.writerow([people[i]["msisdn"]])

    # --- external schemas ---
    active_idx = sorted(rnd.sample(range(n), int(n * a.active_ratio)))
    lines = ["BEGIN;", "TRUNCATE subscription.subscribers, chat.chat_history, "
             "provider.provider_appearances, provider.provider_impressions RESTART IDENTITY;"]
    sub_rows = []
    sid = 0
    for i in active_idx:
        for plan in rnd.sample(PLANS, rnd.choice([1, 1, 1, 2])):
            sid += 1
            created = datetime.combine(today - timedelta(days=rnd.randint(1, 400)), datetime.min.time())
            nb = created + timedelta(days=rnd.randint(1, 30))
            sub_rows.append(
                f"({sid},{sql_str(people[i]['msisdn'])},{sql_str(plan)},NULL,"
                f"'{created.isoformat()}+03','{created.isoformat()}+03','{nb.isoformat()}+03',NULL,0,NULL,"
                f"{rnd.randint(0, 50)},{rnd.randint(0, 100)},{rnd.randint(0, 40)},1,{str(rnd.random() < 0.3).lower()},"
                f"0,NULL,NULL,NULL)"
            )
    lines.append(
        "INSERT INTO subscription.subscribers (id,customer_msisdn,plan_code,opt_in_log_id,created_at,updated_at,"
        "next_billing_at,last_charged_at,retry_count,last_failure_reason,total_charge_attempts,"
        "payment_potential_score,successful_charge_count,billing_priority,has_mpesa_success,"
        "daily_charge_attempts_count,daily_charge_attempts_date,billing_holiday_until,billing_holiday_grant_id) VALUES\n"
        + ",\n".join(sub_rows) + ";"
    )

    # chat: session_id = <msisdn>-DD-MM-YYYY (the format app.analytics.engagement parses)
    chat_rows = []
    cid = 0
    engaged = rnd.sample(range(n), n // 5)
    for i in engaged:
        for _ in range(rnd.randint(1, 4)):
            d = today - timedelta(days=rnd.randint(0, 45))
            sess = f"{people[i]['msisdn']}-{d:%d-%m-%Y}"
            for _m in range(rnd.randint(1, 9)):
                cid += 1
                typ = rnd.choice(["human", "ai"])
                chat_rows.append(f"({cid},{sql_str(sess)},"
                                 f"{sql_str(json.dumps({'type': typ, 'data': {'content': 'synthetic message'}}))}::jsonb)")
    chat_rows.append(f"({cid + 1},'not-a-session-id',{sql_str(json.dumps({'type': 'human'}))}::jsonb)")
    lines.append("INSERT INTO chat.chat_history (id, session_id, message) VALUES\n" + ",\n".join(chat_rows) + ";")

    app_rows, imp_rows = [], []
    for k, i in enumerate(rnd.sample(range(n), n // 10), start=1):
        t = datetime.combine(today - timedelta(days=rnd.randint(0, 45)), datetime.min.time()) + timedelta(
            minutes=rnd.randint(0, 1439))
        prov = f"PRV{rnd.randint(1, 40):03d}"
        app_rows.append(f"({k},{sql_str(prov)},{sql_str(people[i]['msisdn'])},'synthetic search','{t}','{t}')")
        if rnd.random() < 0.4:
            imp_rows.append(f"({len(imp_rows) + 1},{sql_str(prov)},{sql_str(people[i]['msisdn'])},'{t}','{t}')")
    lines.append("INSERT INTO provider.provider_appearances (id,provider_id,customer_msisdn,search_query,"
                 "appeared_at,created_at) VALUES\n" + ",\n".join(app_rows) + ";")
    lines.append("INSERT INTO provider.provider_impressions (id,provider_id,customer_msisdn,viewed_at,created_at) "
                 "VALUES\n" + ",\n".join(imp_rows) + ";")
    lines.append("COMMIT;")
    (out / "external_fixtures.sql").write_text("\n".join(lines) + "\n")

    zone_sql = ["INSERT INTO campaign.zone_configs (code, label) VALUES"]
    zone_sql.append(",\n".join(f"({sql_str(c)},{sql_str(lbl)})" for c, lbl in ZONES))
    zone_sql.append("ON CONFLICT (code) DO NOTHING;")
    (out / "campaign_fixtures.sql").write_text("\n".join(zone_sql) + "\n")

    manifest = {
        "seed": a.seed, "today": a.today, "base_size": n, "active_subscribers": len(active_idx),
        "subscription_rows": len(sub_rows), "chat_rows": len(chat_rows), "dnd": len(dnd),
        "provider_appearances": len(app_rows), "provider_impressions": len(imp_rows),
        "files": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in sorted(out.iterdir()) if p.name != "manifest.json"},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(json.dumps({k: v for k, v in manifest.items() if k != "files"}))


if __name__ == "__main__":
    main()
