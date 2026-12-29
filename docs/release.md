# Release candidate runbook (Phase 5 preparation)

**Nothing here is executed without the owner's production go/no-go.**
The candidate deploys with **customer dispatch and automatic scheduling
OFF** (migration 0015 creates both switches `false`); real messaging starts
only when an authorised person turns dispatch on in the portal after the
approved rollout stage. The legacy PHP runner stays in service.

## 1. Pre-flight (read-only)

1. `git log --oneline -1` matches the approved candidate commit.
2. `alembic current` on production prints `0010` (verified 2026-12-26).
3. Backup: `deploy/scripts/backup_and_verify.sh` → `VERIFIED` written.
4. `TRUSTED_PROXY_CIDRS` = the `campaign-engine_campaign-net` subnet
   (`docker network inspect campaign-engine_campaign-net` → currently
   `172.20.0.0/16`); confirm it is unchanged on deploy day.
5. Gateway owner confirms capacity and coexistence with legacy traffic for
   the approved stage volume (`channel_configs.tps_allocation`, global
   limit, `DISPATCH_TPS_SAFETY_MARGIN_PCT`).

## 2. Deploy (switches stay OFF)

```bash
docker compose build backend-api worker-* frontend   # or pull the tagged images
docker compose run --rm migrate                       # 0010 -> 0015, campaign schema only
docker compose up -d                                  # dispatch-sms: 3 replicas
```

Verify: `alembic current` = `0015`; `GET /api/v1/system/settings` →
both switches `false`; every container healthy; dashboard shows no
CRITICAL alerts; `select count(*) from campaign.campaign_runs where status in
('RUNNING','SCHEDULED','READY')` = 0 (no stale or unauthorised work).

## 3. Rollback

* **Full rollback to the current production state** (verified on a restore of
  the production backup: 0010 → 0015 → 0010, data preserved): stop the new
  containers, `docker compose run --rm migrate alembic downgrade 0010`,
  redeploy the previous images (`config/image_ids.txt` in the backup).
  Downgrading drops the Phase 2–4 tables (claims, approvals, schedules,
  executions, alerts, reconciliations) — take a verified backup first.
  Running the 0010-era images against schema 0015 is **not** verified; do
  not mix them.
* Last resort: restore the verified dump into a new database and repoint
  (never over the live database without an approved runbook).
* **Emergency stop at any time:** Settings → Operations → *Customer
  dispatch: Disable* (takes effect within seconds; commands wait in Kafka).

## 4. Release checklist (all must be ticked or explicitly accepted)

| # | Item | Status |
|---|---|---|
| 1 | Upgrade path 0010 → 0015 on a restore of the production backup | verified (staging scratch DB) |
| 2 | Downgrade 0015 → 0014 → 0015 and full downgrade 0015 → 0010 | verified |
| 3 | Verified backup taken on deploy day | deploy-day task |
| 4 | `campaign_app` is SUPERUSER (owner-accepted exception, still true 2026-12-26) | **exception — keep listed** |
| 5 | Credential rotation (Kannel shared credential in legacy Git, DB password, JWT secret) — Phase 1 report §6.4 | **pending coordinated approval** |
| 6 | Dependency exceptions (`.github/security-exceptions.md`: starlette 1.x, Next.js 16, python-jose, ecdsa) | **exceptions — keep listed** |
| 7 | TPS: ceiling 200, margin 2.5 % = 195 effective, channel caps 200 (shared budget) | approved 2026-12-29 |
| 8 | Projection max age 2 h (`SUBSCRIPTION_PROJECTION_MAX_AGE_HOURS=2`; code default 48) | needs approval |
| 9 | 3 `worker-dispatch-sms` replicas in production | needs approval (replica change) |
| 10 | `TRUSTED_PROXY_CIDRS` set from the deployment network | prepared |
| 11 | `ALERT_OTLP_LOGS_URL` = AfyaCall collector (`http://192.168.1.10:4318/v1/logs`) and an alert route to people | needs collector owner confirmation |
| 12 | Daily backup timer (`deploy/systemd/campaign-backup.*`) installed | needs approval |
| 13 | Retention policy | disabled until approved |
| 14 | Dispatch and automation switches OFF after deploy | enforced by migration; verify |
| 15 | No READY/RUNNING/SCHEDULED runs, no unpublished dispatch commands after deploy | verify |
| 16 | Consent/DND/exclusion: generic `AFYACALL_SUBSCRIBER` exclusion default, DND union of active lists, 7-day cooldown | unchanged |
| 17 | Legacy runner not retired | owner decision after rollout |
| 18 | Production Docker log rotation (unbounded today, Phase 1 P1-7) | recommended |

## 5. Campaign Intelligence v1.0 upgrade (0015 → 0019)

The upgrade is additive and touches the `campaign` schema only. The switches stay as they are (OFF). Nothing
activates automatically: plans start as DRAFT, and existing campaigns keep their approvals, because the
strategy keys enter the approval hash only when they differ from their defaults.

1. Pre-flight as in §1, with `alembic current` = `0015`. Take a verified backup.
2. `docker compose build`, then stop the engine's app containers (`docker compose stop backend-api frontend
   worker-*`; Kafka, Redis and nginx stay up), then `docker compose run --rm migrate && docker compose up -d`.
   Migrating with the old workers running deadlocks in 0017 (seen on 2026-12-29; it rolled back cleanly).
   * 0016 seeds the frequency ledger: engine contacts from the last 168 h, plus one weight-2 hold per MSISDN
     that still has a legacy cooldown.
   * 0017, 0018 and 0019 create empty tables. 0019 also removes the rc1 system consent DND list if one
     exists; operator-managed DND lists are untouched.
3. Verify:
   * `alembic current` = `0019`
   * `select count(*), min(contacted_at) from campaign.contact_frequency where source='LEGACY_IMPORT'`
     matches the MSISDNs that still have a legacy cooldown
   * worker-analytics logs `analytics.refresh` without failures within 10 min
4. Rollback:
   * Stop the new containers.
   * `alembic downgrade 0015`. This drops the ledger, templates, variants, plans and projections, and maps
     `FREQUENCY_CAP` / `NOT_SUBSCRIBED` / `LIFECYCLE_NOT_MATCHED` / `NO_VARIANT` suppression reasons back
     to legacy reasons.
   * Redeploy the v0.2.0 images.

   Cooldown continues to protect customers after a rollback.
