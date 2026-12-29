# AfyaCall Campaign Engine — Architecture

Status: Phases 1-7 implemented and verified live, plus two post-Phase-7
addenda - most recently phone numbers, SMS 2FA, sliding sessions, and
self-service profile management (migration 0009, see "Post-Phase-7
addendum #2" below). This document is the durable reference;
`/root/.claude/plans/buzzing-meandering-rocket.md` is the session's working
plan and duplicates parts of this for history; `docs/decisions.md` has the
full log of live verifications and bugs found.

## Why this exists

AfyaCall's current campaign process (SMS/IVR/Doctor to a 17M+ MSISDN base)
is entirely manual: TXT/CSV files, hand-run PHP/Python scripts in `screen`
sessions, manual DND/subscriber filtering, hand-sliced daily rotation
(~2-2.5M/day), and uncoordinated dispatch to Kannel. The real SMSC ceiling is
a **global 200 TPS**, not per-script — the legacy `smsmaster.php`/
`drmaster.php` scripts have *no* rate limiting at all (only `ivrmaster.php`
does), so concurrent scripts can and do exceed the gateway's real capacity,
backing up inside Kannel. There's no queue manager, no audit trail, no
resumability after a crash, and a recurring manual handoff to a data analyst
for reporting.

This platform replaces that with: PostgreSQL (existing instance, new
`campaign` schema) as source of truth, Kafka as the durable execution queue,
Redis for distributed coordination and the global rate limiter, Python
workers for high-volume processing, FastAPI as the control-plane API, and a
Next.js operator portal. See the requirements document
(`AfyaCall_Campaign_Engine_Requirements_and_Architecture_v1.docx`) for the
full original spec, and the legacy codebase at `/home/derrick/sourcecode`
for the business logic this replaces (referenced throughout this doc where
relevant).

## Core principle (never invert)

```
PostgreSQL = source of truth
Kafka      = durable event backbone + work queue
Redis      = distributed coordination + rate limiting + cache
Python     = high-volume processing + workers
FastAPI    = control-plane API
Next.js    = admin portal
Kannel     = downstream SMS gateway (never the queue)
Global 200 TPS = hard constraint, enforced centrally, never per-worker
```

## PostgreSQL `campaign` schema

The existing AfyaCall Postgres instance (`192.168.1.11:5432`, db `afyacall`)
is reused — **never a second database**. A dedicated `campaign` schema holds
every table this platform owns. A least-privilege role, `campaign_app`,
owns that schema and has `SELECT`-only access to `subscription.subscribers`
(the one existing table this platform reads) — nothing else outside
`campaign.*`. See `deploy/scripts/bootstrap_db.sh` for the one-time
superuser bootstrap that creates this role/schema/grant (run once, outside
Alembic, since role/cross-schema-grant creation is an infrequent
administrative action).

MSISDN canonical format: `255` + 9 digits (`VARCHAR(12)`, `CHECK
(customer_msisdn ~ '^255[0-9]{9}$')`) on every MSISDN column. **Note:** the
requirements doc's ASCII placeholder `255xxxxxxxxxxx` is imprecise; the
legacy PHP scripts' actual working regex (`^255\d{9}$`) and real Tanzanian
mobile numbering (country code + 9-digit subscriber number) both confirm 12
digits total, not 13 — this was caught and fixed via a live constraint
violation during Phase 1 verification (see `docs/decisions.md`).

### Table groups

- **Reference/config**: `zone_configs` (supports a parent hierarchy — legacy
  bases carry both `TERRITORY` and coarser `COMMERCIAL_REGION`),
  `channel_configs` (per-channel sender_id/tps_allocation — fixes the legacy
  inconsistency where `drmaster.php` used `"AFYACALL"` as sender id while
  `smsmaster.php`/`ivrmaster.php` used `"15723"`), `users` (role is an FK
  to `roles.code`, not a fixed set - see "Post-Phase-6 addendum"; also
  carries `phone`, `two_factor_enabled`, and `last_login_at/ip/browser` -
  see "Post-Phase-7 addendum #2"), `roles`
  + `role_permissions` (GUI-configurable role → `Action` grants; 5 seeded
  system roles, plus any custom ones created via the portal),
  `otp_codes` (purpose-tagged SMS one-time-codes for login 2FA, password
  change, and password reset), `user_sessions` (the sliding-30-minute
  session backing each JWT's `sid` claim); `users.phone` is `UNIQUE`
  (migration `0010`, since it's the sole OTP delivery target - two
  accounts sharing one phone would receive each other's codes),
  `import_profiles` (reusable column-mapping templates), `customer_products`.
- **Import pipeline**: `imports` (full import state machine), `import_staging_rows`
  (transient, per-import preview data).
- **Base data**: `bases`, `base_versions` (immutable per-commit snapshot,
  exactly one `is_current=true` per base via partial unique index),
  `base_members` — promoted columns (`territory`, `gender`, `age`,
  `arpu_segment`) plus a `source_snapshot JSONB` catch-all for the richer
  telco attributes real legacy bases carry (`SUB_TYPE`, `SMARTPHONE_USER`,
  `ACS_CHARGE`, `VAS_USER`, `COMMERCIAL_REGION`, ...) that the requirements
  doc's basic MSISDN/age/gender/zone model doesn't mention.
- **DND**: `dnd_lists` (versioned), `dnd_records` — "on DND" = union of all
  active records across active lists.
- **Subscription state**: `customer_subscription_state`, keyed
  `(customer_msisdn, product_code)` — **per-product, not one flat boolean**.
  This directly reflects a real finding from the legacy codebase:
  `matched_msisdns.py` computes campaign exclusion by intersecting two
  *separate* per-product "not subscribed" files (DOCSUB, CHATBOT), which is
  concrete evidence that "subscribed to any product" in practice means
  checking membership across multiple distinct product signals, not one
  table. Synced via batch `COPY`+`ON CONFLICT` (never per-row remote
  queries — see the anti-pattern note on `not_in_base.py` below); same shape
  works unchanged if a `campaign.subscription-events` Kafka consumer is
  added later.
- **Campaigns**: `campaigns` (`sender_id` optionally overrides every
  channel's default sender ID for the whole campaign;
  `include_staff_notifications` snapshots the staff roster into every run
  when true — see "Post-Phase-5 addendum"), `campaign_runs`
  (`UNIQUE(campaign_id, run_date)`), `schedules`, `rotation_state`
  (`UNIQUE(base_id, zone)` — the **authoritative** resumable rotation
  cursor; replaces the legacy `extract_msisdns.php` pattern of an operator
  hand-editing a start-line constant), `cooldown_state`.
- **Audience**: `audience_snapshots` (frozen per-run header),
  `audience_members` — records both included *and* excluded candidates with
  a reason, so "why was customer X excluded" is always answerable.
- **Messages** (write-heaviest): `messages` — `UNIQUE(campaign_run_id,
  customer_msisdn, channel)` is the canonical idempotency identity used
  throughout dispatch; `sender_id` is resolved once at queue time
  (campaign override, else channel default) and carried on the row so
  dispatch/retry never re-look it up; `message_attempts` — append-only
  attempt/audit detail.
- **Staff notifications**: `staff_contacts` (`name`, `msisdn`, `is_active`)
  — a compliance roster, not linked by FK to `messages` (see "Post-Phase-5
  addendum") so a removed staff member never retroactively affects
  historical message records.
- **Events/audit**: `events` — a transactional outbox (a business
  transaction writes its state change and an outbox row together; a relay
  worker tails unpublished rows and publishes to Kafka, avoiding the
  dual-write problem without XA transactions); `audit_logs` — every
  high-impact action.
- **Analytics**: `analytics_rollups` — one cached row per `campaign_run_id`
  (core metrics + chat/provider engagement JSONB), computed once by
  `worker-analytics` when a run completes rather than recomputed on every
  dashboard view - see the Phase 7 entry below and `docs/decisions.md`.

### Partitioning

Every high-volume table needing a uniqueness constraint (`base_members`,
`audience_members`, `messages`) is **HASH-partitioned on the column that's
also in its uniqueness constraint** (`base_version_id` / `campaign_run_id`,
32 partitions each) — PostgreSQL requires unique constraints on partitioned
tables to include the partition key, and these tables' natural idempotency
keys already contain a good hash-distribution column. Append-only,
no-cross-partition-uniqueness-needed audit tables (`message_attempts`,
`events`, `audit_logs`) are **RANGE-partitioned by time** instead, so
retention is "drop old partitions," with a `DEFAULT` partition on each to
catch anything outside the pre-created window.

`message_attempts` denormalizes `campaign_run_id` from `messages` purely so
its FK to `messages(campaign_run_id, id)` — the only way to reference a row
in a table whose PK must include the partition key — is expressible.

**Operational runbook note:** the initial migration pre-creates RANGE
partitions through 2027-12 (monthly tables) / ~6 months out (weekly
`events` partitions). A periodic ops job must create further partitions
before that window runs out; the `DEFAULT` partition prevents hard failures
in the meantime but should not become the steady-state destination for new
rows (query performance degrades without partition pruning).

## Kafka

8 logical topics — deliberately not one per status/retry variant:

| Topic | Key | Partitions | Retention | Purpose |
|---|---|---|---|---|
| `campaign.import.events` | import_id | 6 | 14d | import lifecycle |
| `campaign.audience.events` | campaign_run_id | 6 | 14d | audience-gen lifecycle |
| `campaign.dispatch.sms` | customer_msisdn | 12 | 48h | SMS dispatch commands |
| `campaign.dispatch.ivr` | customer_msisdn | 12 | 48h | IVR dispatch commands |
| `campaign.dispatch.doctor` | customer_msisdn | 12 | 48h | Doctor dispatch commands |
| `campaign.message-events` | message_id | 12 | 48h | attempt/terminal status |
| `campaign.subscription-events` | customer_msisdn | 6 | 14d | future subscription-domain events |
| `campaign.analytics.events` | campaign_run_id | 6 | 14d | rollup feed |

Plus `.dlq` topics (90d retention) on the 3 dispatch topics + message-events.

Dispatch topics are keyed by `customer_msisdn` (not `message_id`) so all
messages for one customer land on the same partition and process in
relative order — a customer can be targeted by overlapping
campaigns/channels, and per-customer ordering matters more here than
perfectly uniform partition load (per-customer volume is inherently low).

**Retry is DB-driven, not Kafka-native**: `messages.status='RETRYING'` +
`next_attempt_at` is authoritative; a retry-scheduler worker polls due work
and re-publishes to the *original* dispatch topic. No `.retry` topics.
**Pause/resume/stop is not a Kafka topic either** — `campaign_runs.status`
in Postgres is authoritative; dispatchers poll it cheaply.

Bootstrapped idempotently by `deploy/scripts/bootstrap-kafka-topics.sh`
(`kafka-topics.sh --create --if-not-exists`), run once by the `kafka-init`
compose service.

## Redis

**Global 200 TPS limiter**: GCRA (leaky-bucket via theoretical-arrival-time)
in one atomic Lua script per dispatch attempt — checks the per-channel
sub-allocation, then the global ceiling; both must pass. A single float
timestamp key per limiter is self-correcting after a Redis restart (worst
case: a brief burst right after restart, never a permanent wedge — an
accepted, documented trade-off). Keys: `campaign:ratelimit:global:tat`,
`campaign:ratelimit:channel:{sms|ivr|doctor}:tat`.

**Locks**: `SET NX PX` + Lua compare-and-delete release + heartbeat-extend.
`campaign:lock:rotation:{base_id}`, `campaign:lock:import:{import_id}` —
concurrency guards only, never the correctness mechanism. Rotation's actual
resumability lives in `rotation_state.last_offset`, committed
transactionally in Postgres — a lost lock just lets a new worker resume
from the DB watermark.

Redis holds nothing that is the system of record.

## Idempotency

Canonical identity: `(campaign_run_id, customer_msisdn, channel)`, enforced
by the `messages` unique constraint. Every stage is a DB compare-and-swap:
audience-gen uses `INSERT...ON CONFLICT DO NOTHING`; queuing is
`UPDATE...WHERE status='CREATED'`; the dispatcher does `UPDATE...WHERE
status='QUEUED'` **before** calling Kannel, so a duplicate Kafka delivery
finds 0 rows and no-ops without ever double-calling Kannel. Kafka offsets
commit only after the DB transition succeeds. Verified live in Phase 1 (see
`docs/decisions.md`): a simulated duplicate delivery's CAS update correctly
affected 0 rows.

**Ambiguous Kannel response** (timeout / unrecognized body): `messages.status
= 'FAILED_UNCONFIRMED'`, never auto-retried — confirmed decision, avoids
risking a duplicate SMS/call to a real customer; surfaced to an ops review
queue instead.

## State machines

- **Import**: `IMPORT_CREATED → STAGED → VALIDATING → PREVIEW_READY →
  APPROVED → COMMITTING → READY | REJECTED/FAILED` (plus `DETECTED`/
  `UPLOADED` at file-arrival).
- **Campaign**: `DRAFT → CONFIGURED → AUDIENCE_GENERATING → READY →
  SCHEDULED → RUNNING ⇄ PAUSED → COMPLETED`, terminal `CANCELLED`/`FAILED`.
- **Message** (Phase 2, enforced by a CHECK on every partition):
  `CREATED → QUEUED | SUPPRESSED | CANCELLED`;
  `QUEUED → SUBMITTING | SUPPRESSED | CANCELLED`;
  `SUBMITTING → SENT | RETRYING | DEAD | FAILED_UNCONFIRMED` (or back to
  `QUEUED` only when the claim is released before anything was sent);
  `RETRYING → QUEUED` (run RUNNING only) `| CANCELLED`. Terminal: `SENT`,
  `DEAD`, `FAILED_UNCONFIRMED`, `CANCELLED`, `SUPPRESSED`. `FAILED` is legacy
  and no longer written. `SENT` means *accepted by Kannel*, not delivered;
  `FAILED_UNCONFIRMED` (the gateway may have accepted it) is never retried
  automatically. Details: "Revival Phase 2" below.

## Eligibility & rotation (set-based SQL, not Python loops)

Audience generation is one `INSERT...SELECT` from `base_members` with
`LEFT JOIN`s against active DND records, subscribed products (per campaign's
excluded product list), and cooldown state. This directly replaces the
legacy `not_in_base.py` anti-pattern — pulling all of
`subscription.subscribers` (2.09M rows, confirmed live during Phase 1) into
a Python/pandas set and diffing in application memory — with an indexed
anti-join pushed into Postgres.

Rotation (Phase 2, "membership v2") no longer uses positional offsets —
those shifted whenever the base or eligibility changed, silently skipping or
repeating customers. `rotation_members` holds one row per (base, customer):
zone, cycle and state (`RESERVED`/`CONTACTED`/`AMBIGUOUS`/`FAILED`/
`RELEASED`). A zone's selection is the first *quota* eligible members in
MSISDN order that are not consumed in the zone's current cycle and not
reserved by an unfinished run, under a per-base transaction-scoped advisory
lock with the primary key as the final guard. See "Revival Phase 2". This replaces the
legacy `extract_msisdns.php` pattern of an operator hand-editing a
`$start`/`$limit` constant each day (a comment in that script literally
tracks rotation position via tribal knowledge: "ended at 240001").

Full SQL for both is in `/root/.claude/plans/buzzing-meandering-rocket.md`
and will be implemented as the `app.audience`/`app.rotation` modules in
Phase 3/4.

## Docker / networking

Everything except Postgres and Kannel runs in Docker: `nginx`, `frontend`,
`backend-api`, `migrate` (one-shot Alembic job), `kafka` (single-node
KRaft, no Zookeeper), `kafka-init` (idempotent topic bootstrap), `redis`,
and 11 worker services sharing one image (`WORKER_TYPE` env var selects the
loop). Host Postgres (`192.168.1.11`) and Kannel (`192.168.1.10`) are
routable LAN IPs on the same network as the Docker host — reached via
normal bridge-network egress, no `host-gateway` trick needed. Verified live:
this Docker host itself sits at `192.168.1.200` on the same `/24` as both.

Every service runs with `TZ=Africa/Dar_es_Salaam` (see "Post-Phase-5
addendum") — container-local time only, business timestamps stay UTC.

**Port hygiene**: this host already runs other production containers,
including an unrelated `kafka` container on `9092` and a bare-metal
`redis-server` on `6379`. The compose Kafka/Redis services are deliberately
**not** published to the host at all (internal `campaign-net` only) — both
to satisfy "never expose Kafka/Redis publicly" and to avoid colliding with
those pre-existing services. `backend-api`/`frontend` are likewise
unpublished, reachable only through `nginx`. Only `nginx` publishes a host
port: `5674:443`, exactly as specified.

## Nginx

`simba.afyacall.co.tz`, TLS terminated with the wildcard cert from
`/home/derrick/afyacall/` (mounted read-only at `/etc/nginx/certs`). Since
the 2026-12 renewal (revival Phase 1) nginx serves
`afyacall.co.tz.fullchain-2027-06.crt` = leaf + `GoGetSSL RSA DV SSL CA 2`
intermediate (valid to 2027-06-09) with the unchanged key
`afyacall.co.tz.key`; the old leaf-only file is left in place for rollback.
The config file is a single-file bind mount, so edit it **in place**
(preserve the inode) and `nginx -t && nginx -s reload` inside the container. Port 80 redirect block is present in the config for
completeness but not published to the host (only `5674:443` was specified;
publishing 80 as well is a one-line change if the network edge needs it).
`client_max_body_size` raised for large CSV/TXT uploads; `proxy_buffering
off` on `/api/` to avoid buffering issues on async/long-poll endpoints.

## Revival Phase 1 (2026-12-14) — operations additions

Facts corrected during the revival: the shared database is **PostgreSQL 18.6**
(not 12.x); `campaign_app` is currently a SUPERUSER (an owner-accepted
exception to the least-privilege design — staging keeps the intended
least-privilege grants from `deploy/scripts/bootstrap_db.sh`); the `campaign`
schema is part of the `non_billing_pub` logical publication
(`publish_via_partition_root = true`) replicated to `192.168.1.10`.

- **Partition maintenance** — `app.maintenance.partitions` keeps the RANGE
  tables (`events` weekly; `message_attempts`, `audit_logs` monthly) covered
  ≥ 180 days ahead using the exact 0001 strategy (anchors, naming, local
  midnight bounds). Idempotent, create-only, campaign schema only, one short
  transaction per partition (`lock_timeout 3s`, `statement_timeout 30s`),
  refuses to create a partition whose range already has rows in the DEFAULT
  partition. Runs inside `worker-rotation` at start and every
  `PARTITION_MAINTENANCE_INTERVAL_SECONDS` (default 6 h); failures are logged
  at error level (`partitions.maintenance_failed`), recorded in Redis key
  `maintenance:partitions`, and make `worker-rotation` unhealthy through its
  `python -m app.scripts.maintain_partitions --check` healthcheck. Because the
  publication publishes via the partition root, new partitions need no change
  on the subscriber.
- **Logging** — structlog now renders tracebacks (`format_exc_info`) and runs
  `app.core.redaction.redaction_processor` last: credentials in `key=value`,
  URL query strings and `scheme://user:pass@` forms are replaced by `***`,
  canonical MSISDNs are masked to `255XXX******`. The Kannel client redacts
  exception text before it is logged or stored in `message_attempts.response_body`.
- **Backups** — `deploy/scripts/backup_campaign_schema.sh` (read-only
  `pg_dump -n campaign` + Alembic version + config snapshot, 0600). It covers
  only the campaign schema; whole-database backup/PITR is the DB owner's
  responsibility (no WAL archiving was found on 2026-12-14).
- **Staging** — a fully isolated copy of the stack (`docker-compose.staging.yml`,
  project `campaign-engine-staging`, driven only via
  `deploy/staging/stagingctl.sh`): own PostgreSQL 18 / Kafka / Redis /
  volumes, a mock Kannel, synthetic fixtures, an `internal: true` network plus
  host iptables rules (tag `campaign-engine-staging-isolation`), portal on
  `127.0.0.1:5675` only. Details: `reports/campaign-engine/PHASE_1_STAGING_ENVIRONMENT.md`.

## Repository structure

```
afyacall-campaign-engine/
  backend/app/{core,models,schemas,api/routers,services,repositories,
               workers,kafka,redis,gateways,ingestion,audience,rotation,
               analytics,utils}
  backend/migrations/          # Alembic; 0001 creates the full schema
  backend/tests/
  frontend/src/{app,components,features,services,hooks,types}
  backend/app/maintenance/     # partition maintenance (revival Phase 1)
  deploy/{nginx,docker,scripts}
  deploy/staging/{mock-kannel,postgres-init,fixtures,nginx}, stagingctl.sh, smoke_test.py
  docs/
  docker-compose.yml           # production (project campaign-engine)
  docker-compose.staging.yml   # isolated staging (project campaign-engine-staging)
  .env / .env.example / .env.staging.example
```

## Phased roadmap

1. **Foundation** — done, see `docs/decisions.md` for what was verified
   live.
2. **Ingestion** — done, verified live at full 17M-row real scale (see
   `docs/decisions.md`): import_profiles/imports/staging/base commit, a
   csv-module-based streaming parser (chunked, malformed-row-tolerant —
   reproduces and correctly handles the exact `not_in_base.py` legacy bug
   class), MSISDN normalizer, GUI upload + server-drop scanner,
   Kafka-driven (`campaign.import.events`) async stage/commit via
   `worker-ingestion`, Odoo-like preview/approve/commit, transactional
   outbox + `worker-outbox-relay` now doing real work (not a stub), and a
   `campaign:lock:import:{id}` Redis lock (finally wired up after a real
   concurrency bug forced the issue — see decisions.md #21) guarding the
   stage/commit critical section against overlapping workers.
3. **Eligibility/DND/Subscriber** — done, verified live (see
   `docs/decisions.md`): DND import reuses the entire Phase 2 pipeline
   (`imports.import_kind` branches `commit_import` between
   `base_members`/`dnd_records`); subscriber sync is a same-database
   set-based `INSERT...SELECT`/`UPDATE` pair against the real
   `subscription.subscribers` (never a Python-side diff, replacing the
   `not_in_base.py` anti-pattern directly); `POST /audience/preview`
   implements the eligibility query below as a real endpoint, verified
   both for exact correctness (a hand-computed 10-row fixture using real
   subscriber MSISDNs) and at real 17M-row scale (18.5s).
4. **Campaign Engine/Rotation** — done, verified live (see
   `docs/decisions.md` #28-32): `POST /campaigns` (full validation against
   base/DND/zone existence), `POST /campaign-runs` (creates the run,
   writes the outbox event that triggers `worker-audience`),
   `GET /audience/runs/{id}/members` (paginated). Rotation
   (`app.rotation.engine.rotate_zone`) runs per-zone inside one
   transaction guarded by `campaign:lock:rotation:{base_id}`, folded into
   `worker-audience` rather than a separate rotation worker (a standalone
   process would need cross-process coordination for what is fundamentally
   one atomic step). Crash-resume verified two ways: a real `docker kill
   -9` of the worker mid-flight followed by clean Kafka redelivery, and a
   deterministic test that pre-commits one zone then confirms
   `generate_audience()` skips it and finishes the rest with zero
   duplicates. Cycle-wrap (a zone's eligible pool exhausted, cursor wraps
   to a new cycle) exercised as a side effect of the same test.
5. **Kafka Execution/Dispatch** — done, verified live (see
   `docs/decisions.md` #34-38): `POST /campaign-runs/{id}/{start,pause,
   resume,stop}`, `GET /messages/runs/{id}` (paginated, status-filterable),
   `POST /messages/{id}/retry`. `worker-scheduler` materializes+publishes
   a run's messages on start; `worker-dispatch-{sms,ivr,doctor}` call the
   real Kannel HTTP API (`app.gateways.kannel`) under a GCRA rate limiter
   (`app.redis.ratelimit`, global 200 TPS + per-channel sub-allocations,
   burst=0 - a burst>0 parameterization was tried first and measured to
   never converge to the ceiling within a realistic run's duration, see
   decisions.md #34); `worker-retry-scheduler` polls DB-driven retries
   (`messages.status='RETRYING' AND next_attempt_at<=now()`) and
   republishes to the original dispatch topic - no `.retry` topics.
   Pause/resume is DB-authoritative: a dispatcher's claim CAS checks
   `campaign_runs.status='RUNNING'` inline, so a paused run's queued
   messages are simply never claimed (verified live with the consumer
   actively polling, not stopped); resume republishes them. All 4 Kannel
   response classes (SENT/permanent-fail/transient-fail/ambiguous-timeout)
   verified end-to-end through the real dispatch pipeline against a mock
   Kannel server, then confirmed against one real live send through the
   actual gateway (192.168.1.10, HTTP 202 / "0: Accepted for delivery",
   classified SENT - exactly matching the assumed format, see
   decisions.md #40). A general Kafka-consumer bug (skipping a commit
   does not actually guarantee redelivery within a live process) was
   found while building this phase and fixed across every consumer in
   the codebase, not just the new ones - see decisions.md #35. The
   Execution Monitor portal page (start/pause/resume/stop controls,
   live per-run message-status counts) is also done - see decisions.md
   #39 for a real UI polling bug found and fixed via a Playwright
   screenshot that didn't match backend state.
6. **Operations** — done, verified live (see `docs/decisions.md` #45-49):
   closed a real gap where 11 read endpoints (bases/DND/campaigns/
   campaign-runs/imports/system config) had no auth at all - confirmed via
   unauthenticated `curl` returning real data, fixed with
   `Action.CAMPAIGN_VIEW`, re-verified 401/403 afterward. Full user
   management (`/users`, CRUD, self-deactivate/self-delete/self-role-change
   guards). Audit logging (write-path built in the Phase 5 addendum, see
   #43) extended to every remaining high-impact action - import approve/
   reject/retry, campaign create, run start/pause/resume/stop, manual
   message retry, subscription sync - with a real atomicity bug caught and
   fixed along the way (the run-lifecycle audit row now commits in the
   same transaction as the state change it describes, not a separate one
   after). Frontend RBAC gating (`useAuth().can()`) applied to every
   mutation control across the portal - ergonomics only, the API 403
   remains the actual security boundary.

   **Post-Phase-6 addendum** (see decisions.md #50-54): roles and their
   permission sets became fully GUI-configurable. `campaign.roles` +
   `campaign.role_permissions` replace the hardcoded `Role` StrEnum +
   `ROLE_ACTIONS` dict; a new "Roles & Permissions" page renders an
   actual permissions matrix (click a cell to grant/revoke) and supports
   creating custom roles with any subset of the fixed `Action` catalog.
   `Action` itself stays fixed (each value is a real
   `require_action(Action.X)` call already wired into an endpoint - there
   would be nothing for a GUI-invented action to gate). Two guards prevent
   a lockout: `SUPER_ADMIN`'s permissions can't be edited (always every
   action), and system roles can't be deleted. `GET /auth/me` now returns
   the user's actual computed permission list (not just their role name),
   so `useAuth().can()` reads real backend state directly - the static
   frontend permission mirror this phase originally built is gone, along
   with the drift risk it was flagged as carrying. A useful consequence,
   verified live: editing a role's permissions takes effect for every
   user holding that role immediately, using their existing session
   token, since permissions are computed fresh per request rather than
   baked into the JWT.
7. **Analytics** — done, verified live against real production data (see
   `docs/decisions.md` #55-60): closed a real gap where a campaign run
   never naturally left `RUNNING` once dispatch finished - `worker-
   message-events` (a real consumer for the first time; `campaign.
   message-events` had existed since Phase 5 with nothing reading it)
   detects every message reaching a terminal status and flips the run to
   `COMPLETED`, publishing to `campaign.analytics.events`, which
   `worker-analytics` (also real for the first time) consumes to compute
   and cache that run's rollup in `campaign.analytics_rollups` - once,
   not on every dashboard view. Reusable primitives (`app.analytics.
   core_metrics/engagement/conversion`, callable with an arbitrary
   MSISDN set + window, not hardcoded to one campaign) implement every
   requirements-doc §31/§32 metric: core metrics (audience/sent/failed/
   success rate/actual TPS/zone/channel/demographic breakdown), and the
   exact promo-analytics definitions (APU/HGU/Engagement Rate = HGU/APU/
   avg messages per user/days-active distribution) against
   `chat.chat_history` - a real external table (2.08M rows, read-only
   grant added this phase) whose `session_id` encodes `"{msisdn}-{dd-mm-
   yyyy}"`, verified live against 99.99% of real rows before relying on
   it. Attribution is honestly scoped to what the source database
   actually contains: subscription/product-activation via `campaign.
   customer_subscription_state` (correlation, not causation - documented,
   not overstated), "doctor calls" via `provider.provider_appearances`/
   `provider_impressions` (the real proxy - a marketplace discovery
   event, not a telephony call log, which doesn't exist), and IVR
   engagement omitted entirely (no engagement log exists beyond dispatch
   outcome, already covered by core metrics) rather than fabricated.
   Dashboard: a new Reports & Analytics page (campaign/run selector,
   stat tiles, stacked bar charts colored by message status using the
   dataviz skill's method - validated palette, hover tooltips, legends),
   verified in a real browser against real live-changing production chat
   data, not a static fixture.

## Post-Phase-5 addendum — sender ID, staff notifications, timezone

Operator catch-up (migration 0006), verified live - see `docs/decisions.md`
#41-44 for full detail:

- **Sender ID**: the real per-product values are SMS/IVR = `"15723"`,
  DOCTOR = `"AFYACALL"` (the 0001 seed had DOCTOR wrong). Two-level
  GUI-editable config: `channel_configs.sender_id` is the system-wide
  default per channel (`PUT /system/channels/{channel}/sender-id`);
  `campaigns.sender_id` optionally overrides it for one campaign's entire
  dispatch. Resolved once at queue time (`COALESCE(campaign override,
  channel default)`) and persisted onto `messages.sender_id` so the
  dispatch/retry hot path never re-queries config.
- **Staff compliance roster** (`campaign.staff_contacts`, full CRUD at
  `/staff`): `campaigns.include_staff_notifications`, when true,
  snapshots every active staff contact into that run's `messages`
  alongside the real audience at queue time - same mechanism as the
  audience insert, no FK from `messages` to `staff_contacts` (so removing
  a staff member later never touches historical message records).
- **Audit logging actually writes now**: `GET /audit` existed since Phase
  1 but nothing wrote to it. `app.services.audit.write_audit_log` is the
  first real write-path, used by staff CRUD and channel sender-ID edits -
  both compliance/config-sensitive actions. Full audit coverage of every
  high-impact action remains Phase 6 scope.
- **Container timezone**: `TZ=Africa/Dar_es_Salaam` + `tzdata`, build- and
  run-time, across every service. All business timestamps are already
  `TIMESTAMPTZ` (stored UTC regardless) - this only affects container-local
  time display (logs, etc.), not correctness or storage.

## Post-Phase-7 addendum #2 — phone numbers, SMS 2FA, sliding sessions, self-service profile

Migration `0009`, verified live end-to-end including a first real-browser UI
pass - see `docs/decisions.md` #63-72 for full detail:

- **Phone numbers on users** (`users.phone`, `CHECK ^255[0-9]{9}$`) are now
  a required field on user creation and the delivery channel for every
  security-sensitive message this addendum adds - OTPs and welcome/reset
  credentials alike. Existing users with no phone (in practice, only the
  seed admin) were migrated to `two_factor_enabled=false` rather than
  left at the new default of `true`, avoiding a self-inflicted lockout.
- **SMS 2FA on login** via a purpose-tagged `otp_codes` table
  (`LOGIN_2FA` / `PASSWORD_CHANGE` / `PASSWORD_RESET`) rather than three
  separate tables - same "reusable primitive" pattern as
  `customer_subscription_state`'s `product_code` column. Codes are 3
  digits + 1 uppercase letter at a random position
  (`app.services.otp_service._generate_code`), hashed with the same
  bcrypt helpers as user passwords, sent via the existing
  `app.gateways.kannel.send()` dispatch path with a dedicated
  `OTP_SENDER_ID="AFYACALL"`. `two_factor_enabled` gates *login* OTP
  only - password change and forgot-password always require OTP
  regardless of that setting, since a credential change is treated as
  higher-risk than an ordinary login.
- **Sliding 30-minute sessions** (`SESSION_IDLE_TIMEOUT_MINUTES`), layered
  under a longer JWT ceiling (`JWT_ACCESS_TOKEN_EXPIRE_MINUTES=480`) rather
  than replacing it: the JWT carries a `sid` claim into a DB-backed
  `user_sessions` row, and that row's `last_activity_at` - not the JWT's
  own expiry - is what `get_current_user()` actually checks and extends
  on every request. Caught and fixed a real bug pre-ship: `get_db()`
  never auto-commits, so the session-touch update needs its own explicit
  `db.commit()` independent of the endpoint's business transaction, or it
  silently rolls back on every plain `GET`. Verified live by manually
  aging a session past 30 minutes (rejected despite a still-valid JWT)
  and by aging one to 25 minutes then confirming one real request bumped
  `last_activity_at` to within 68ms of wall-clock now.
- **Non-enumerating forgot-password**: `POST /auth/forgot-password/request`
  always returns the same response shape whether or not the identifier
  matches a real account - a dummy `pending_token` is generated for
  unmatched identifiers that can never successfully verify, so there's no
  API-response oracle for account discovery.
- **Login accepts email or phone** in a single identifier field,
  disambiguated server-side by `^255[0-9]{9}$`.
- **Admin never sees a plaintext password**: `POST /users` no longer
  accepts a client-supplied password at all - a temp password is
  generated server-side and delivered only via welcome SMS (with
  `PORTAL_URL`); a new `POST /users/{id}/reset-password` applies the same
  posture to admin-triggered resets.
- **"Manage Users" split from "Roles & Permissions"** into two dedicated
  portal pages/nav items - the former is user CRUD plus new
  phone/2FA-status/last-login (timestamp, browser, IP) columns; the
  latter (unchanged from the Post-Phase-6 addendum) is the role → action
  matrix. A new self-service `/profile` page (reached from the sidebar's
  user-identity row) covers name/email/phone edits, the 2FA toggle
  (disabled without a phone), and an OTP-gated change-password flow.
- **One shared `OtpInput` frontend component** (4 auto-advancing,
  auto-verify-on-completion boxes, plus an explicit Confirm-button
  fallback) reused across login 2FA, forgot-password, and profile
  change-password - verified in a real browser (a disposable Playwright
  container on the app's own Docker network, correct Host header/SNI, no
  mocking) rather than only at the component level: the 2FA step
  genuinely withholds a token until verified, the 4th typed character
  genuinely auto-submits with zero clicks, and `/users` genuinely renders
  a just-completed login's real last-login/browser/IP data.

## Post-Phase-7 addendum #4 — idle auto-logout enforced client-side too

A genuinely idle tab sends no requests at all, so the server-side idle
check inside `get_current_user()` (addendum #2 above) never got a chance
to run - "auto logged out after N minutes idle" silently never fired for
a truly inactive tab. Fixed by adding a client-side idle timer to
`AuthProvider.tsx`: `GET /auth/me` now also returns
`session_idle_timeout_minutes` (previously server-only config), and the
frontend independently tracks elapsed local idle time, forcing a logout
the moment it crosses that value - no request needed to discover the
session had gone stale. Verified with a real ~85-second timed browser
test against a temporarily-shortened 1-minute timeout (restored to 30
afterward): the tab redirected itself to `/login` with a cleared token,
zero interaction, well inside the expected window. See
`docs/decisions.md` #74.

## Post-Phase-7 addendum #5 — pre-logout warning modal

`SessionTimeoutModal` (centered backdrop + card, amber alarm-clock icon,
live countdown, "Stay signed in" / "Sign out now") appears once local idle
time reaches within `min(30s, idleTimeoutMs / 2)` of the real auto-logout
added in addendum #4 - a friendlier notice layered in front of that
existing mechanism, not a replacement for it. The idle-check interval
moved from 15s to 1s ticks so the countdown visibly moves; state is always
recomputed on each tick rather than read back from React state, to avoid a
stale-closure bug in an effect that only re-runs on `[user]`. "Stay signed
in" resets the local idle clock (a real click already extends it via the
existing activity listeners) and hides the modal; ignoring it still ends
in the same `logout()` from addendum #4. Verified with one continuous
timed browser test covering the full cycle - warning appears with a
genuinely decrementing countdown, "Stay signed in" provably resets the
clock (confirmed still-authenticated well past where the original,
un-reset timeout would have fired), the warning reappears on its own new
schedule, and full auto-logout still fires when truly ignored. See
`docs/decisions.md` #75.

## Revival Phase 2 (2026-12-15) — core engine reliability & performance

Staging-verified; not deployed to production. Evidence and numbers:
`reports/campaign-engine/PHASE_2_*.md`.

### Dispatch (one submission attempt)

1. **Prefilter** per run and batch (`eligibility_service.load_dispatch_candidates`,
   partition-pruned): DND, subscriber exclusion, cooldown and run state are
   re-checked immediately before submission. Ineligible messages become
   `SUPPRESSED` with a reason and consume no rate-limit capacity.
2. **Claim**: `QUEUED → SUBMITTING` compare-and-set with a fresh
   `claim_token`, `claimed_at`, `claimed_by`, **committed** before anything
   else. No transaction or row lock is held during the HTTP call.
3. **Rate-limit slot** (after the claim, immediately before sending): shared
   Redis GCRA reservation limiter (`app.redis.ratelimit`) with per-second
   caps per channel (`channel_configs.tps_allocation`, the single source of
   truth) and globally (`GLOBAL_TPS_LIMIT`), Redis server time, no burst.
   A channel allocation is that channel's own cap (clamped to the global
   ceiling), not a reserved share: all channels draw from one global
   per-second budget, so one active channel can use the whole ceiling and
   concurrent channels together never exceed it. Production: 200 with a
   single 2.5 % margin = 195 TPS effective. If
   no slot comes within `DISPATCH_RATELIMIT_MAX_WAIT_SECONDS` or Redis is
   unavailable (**fail closed**), the claim is released back to `QUEUED`. A slot the worker wakes for more than
   `DISPATCH_SLOT_MAX_LATENESS_MS` late is discarded and a new one reserved,
   so scheduling jitter cannot push a gateway second over the cap.
4. **Send** through a pooled keep-alive httpx client
   (`app.gateways.kannel`), classified as:
   accepted / accepted-queued → `SENT`; 400/401/403/404 → `DEAD`;
   500/503 and not-transmitted (connect refused/timeout, pool timeout) →
   `RETRYING` (bounded by `max_attempts`, exponential backoff);
   read/write timeout, connection reset after sending, protocol errors,
   unexpected status or body → `FAILED_UNCONFIRMED`.
5. **Outcome** in its own idempotent transaction guarded by the claim token
   (6 attempts): message status, `message_attempts` row, cooldown (on `SENT`
   and conservatively on `FAILED_UNCONFIRMED`, never for staff copies). A
   stale worker whose claim was already resolved by recovery only records a
   `STALE_*` attempt row; it can never overwrite the decision.

The dispatch worker consumes batches (200), runs submissions on a bounded
pool (`DISPATCH_CONCURRENCY`, 8), commits Kafka offsets per partition only
up to the first unresolved record and rewinds the rest; during backoff all
partitions are paused so nothing is skipped. One Python process is
CPU-bound at about 85 TPS; SMS needs 3 replicas (staging `scale: 3`). At the
195 TPS effective ceiling, 3 replicas sustained 182 TPS at the gateway with
a peak of 200 in any sliding second (staging, 2026-12-29).

### Kafka and outbox

Producer: `acks=all`, idempotence, delivery callbacks; `publish_batch`
reports exactly which records were acknowledged. The outbox relay marks only
acknowledged events published. All other consumers use
`app.workers.runtime.ReliableConsumer`: commit after processing, revocation-aware,
infrastructure errors retried indefinitely, other errors retried
`max_attempts` times then copied to `<topic>.dlq` and skipped (no poison-pill
blocking). Retries and recovery republishes go through the outbox as
`dispatch.command` events.

### Recovery (`worker-retry-scheduler`, `app.services.recovery_service`)

Every 2 s: due `RETRYING` → `QUEUED` with the command written to the outbox in
the same transaction (only for RUNNING runs; CAS prevents double retries).
Every 30 s: expired `SUBMITTING` claims (`DISPATCH_CLAIM_EXPIRY_SECONDS`) →
`FAILED_UNCONFIRMED` (`CLAIM_EXPIRED`) with conservative cooldown; stranded
`QUEUED` messages are detected with a dispatch-topic offset watermark (every
command published before time *t* has been consumed, so a `QUEUED` row older
than *t* and the threshold lost its command — distinct from normal backlog)
and republished; RUNNING runs are completed and finished runs finalised
(rotation reservations, totals) once nothing is in flight.

### Eligibility and freshness

DND, subscriber exclusion and cooldown are enforced at audience generation,
at run start, and before every submission. The subscriber projection
(`customer_subscription_state`, per product, plan-code mapping
P01 = IVR, P02 = SMS Tips, P03 = Doctor; generic `AFYACALL_SUBSCRIBER`
remains the default exclusion) is refreshed atomically (REPEATABLE READ,
set-based upsert) with `subscription_sync_status.last_success_at`. When it is
older than `SUBSCRIPTION_PROJECTION_MAX_AGE_HOURS` the engine fails closed:
generation → run `FAILED` with a reason; start/resume → 409; dispatch →
run auto-paused. Cooldown defaults to 7 days per category (`GENERAL` when a
campaign has none); a run's own cooldown rows do not suppress its other
channels.

### Rotation and audience snapshot

`app.rotation.engine` (see "Eligibility & rotation"). Finalising a run:
any `SENT` → `CONTACTED`; else any `FAILED_UNCONFIRMED` → `AMBIGUOUS`; else
permanent reject → `FAILED`; otherwise `RELEASED` (selectable again).
Temporarily ineligible customers are picked later in the same cycle. The
audience snapshot's `exclusion_breakdown` gives per-zone non-overlapping
counts (precedence DND > subscribed > cooldown > rotation-consumed), quota,
selected, shortfall, cycle and timings; computed with hash anti-joins
(seconds on a 4.25M-member zone). Inactive zones are skipped and recorded.

### Run lifecycle

No per-message `count(*)`: completion uses EXISTS probes, throttled per run.
Zero-eligible and fully suppressed runs complete; pending retries and
in-flight claims keep a run open; completion is idempotent and stores
reconciled per-status totals in `campaign_runs.stats`. Stop works from
READY/SCHEDULED/RUNNING/PAUSED.

### Observability

Every worker writes `worker:heartbeat:<type>:<host>` (60 s TTL);
`python -m app.scripts.worker_health --check` is the container healthcheck.
`GET /api/v1/system/metrics` returns per-channel/global TPS series,
heartbeats, counters, gauges (Kafka lag, outbox age, retry backlog,
in-flight claims), projection freshness and active-run progress.

### Auth

Redis fixed-window throttles (failed logins per identifier, logins per IP,
OTP SMS per user, OTP verifications per IP, recovery per IP and identifier);
OTP paths fail closed without Redis, password login falls back to an
in-process limiter. Forwarded headers are trusted only from
`TRUSTED_PROXY_CIDRS`. `POST /auth/logout` revokes the session; password
change revokes other sessions, reset revokes all. Auth events are audited.

### Migrations 0011–0014

Additive, campaign schema only: claim columns and the new status CHECK
(0011), cooldown provenance and per-product projection with sync status
(0012), rotation membership (0013), and an upgrade back-fill of cooldown and
rotation history from existing messages (0014).


## Revival Phases 3–4 (2026-12-26) — automation, portal operations, reporting

* **Approval gate.** Every run start (manual or scheduled) requires the
  campaign to be `APPROVED` with an unchanged configuration hash
  (`campaign_service.campaign_config` → sha256: channels, base, exclusions,
  DND, cooldown, allocation, content, sender, schedule). Any edit voids the
  approval and the automation authorisation. One active run per campaign
  (DB partial unique index).
* **Master switches** (`campaign.system_settings`, created OFF):
  `dispatch_enabled` pauses every dispatcher's Kafka assignment (commands
  wait in Kafka; nothing lost); `automation_enabled` stops the scheduler.
  Read through a 2 s per-process cache, fail closed.
* **Scheduler** (`services/automation_service.py`, hosted by
  worker-rotation, 30 s tick under a session advisory lock): per ACTIVE
  schedule of an approved + automation-authorised campaign — prepare at
  `window_start − prepare_minutes_before` (projection refresh, run creation →
  normal audience generation/rotation), start READY runs in the window,
  pause at window close, resume (`continue_next_window`) or stop the
  carry-over at the next window, skip missed days (unless `catch_up_missed`)
  and overlaps. Every decision is written once to `schedule_executions`;
  all state is in Postgres, so restarts are safe. Timezone
  Africa/Dar_es_Salaam. A staging-only clock offset simulates days.
* **Sync.** worker-rotation refreshes every product in use hourly; the
  dispatch prefilter additionally checks the live `subscription.subscribers`
  table for the batch (`DISPATCH_FINAL_SUBSCRIBER_CHECK`).
* **Reconciliation.** `FAILED_UNCONFIRMED` is resolved only by an explicit
  decision with evidence (`message_reconciliations`); a resend needs
  `GATEWAY_CONFIRMED_NOT_SENT`, typed confirmation and a fresh eligibility
  check. One-click retry is DEAD-only.
* **Alerts** (`services/alert_service.py`): evaluated by worker-rotation,
  one open row per key, bounded re-notification, recovery notification,
  sent as OTLP/HTTP JSON logs to the existing AfyaCall collector
  (`ALERT_OTLP_LOGS_URL`).
* **Portal.** Campaign edit/duplicate/archive/approve/schedule, execution
  monitor (TPS, ETA, breakdowns, reconciliation), real-data dashboard,
  operations card (switches, alerts, automation log), DND activation,
  import profiles. MSISDNs are masked without `customer:pii_view`.

## Mandatory campaign hours (Phase 5 completion)

Customer campaign dispatch is permitted only **08:00 ≤ time < 18:30 Africa/Dar_es_Salaam**, every day
(`app/services/campaign_hours.py`; code constants, no setting or switch widens them).

* **Dispatch workers** (SMS, IVR and Doctor) treat closed hours like the kill switch: they pause their Kafka
  assignment, so commands wait and nothing is skipped. Each record is checked again after the rate-limiter
  wait and immediately before the gateway request. Retries, authorised resends, stranded-message recovery
  and replays all re-enter through the dispatchers, so they are covered too.
* **Run start/resume** (manual or scheduled) is refused outside hours (409). **Schedules** must lie inside
  the hours (400). **At 18:30** the worker-rotation tick pauses every RUNNING run, keeping queued messages,
  audience reservations and rotation progress. Scheduled runs follow their continuation policy; manual
  runs are resumed by an operator inside the next window.
* **Fails closed** if the time cannot be established. Audience preparation, imports, analytics,
  subscription sync and monitoring are unaffected, as are OTP and welcome SMS (they do not use the
  dispatchers).
* A request that started before 18:30 completes and records its real outcome. Messages Kannel accepted
  before closing may still be delivered by the SMSC after 18:30.

## Operational e-mail alerts

`deploy/monitoring/campaign_monitor.py` runs from cron every 2 minutes (`/etc/cron.d/campaign-engine-monitor`,
with `flock`) and e-mails `derrick@afyacall.co.tz` through the existing AfyaCall alert mailer
(`/root/cronjob/emails/.env`; credentials are read at run time and never copied).

* **Sources:** the engine's own evaluation (`app.scripts.alert_snapshot`), plus host checks for API health,
  Kafka, Kannel and whether the evaluation itself can run.
* **Persistence and immediacy:** ordinary incidents must hold for 2 consecutive runs. TPS-ceiling and
  outside-hours violations are sent at once.
* **Deduplication:** one consolidated e-mail per new incident set, no repeats unless severity escalates,
  and one recovery e-mail after 2 clear runs.
* **State and logs:** state is kept in `/var/lib/campaign-engine-monitor/state.json`. The log
  (`/var/log/campaign-engine-monitor.log`) is capped at 1 MB with one rotation.

## Campaign Intelligence Platform v1.0 (2026-12-29)

Migrations 0016–0018 add tables to the `campaign` schema only. External schemas are read, never altered.

**Frequency cap** (`frequency_service`, `contact_frequency`): at most **2 campaign messages per MSISDN in any
rolling 168 h**, across all campaigns, products, channels and categories. The cap is a code constant.
PostgreSQL is the ledger.
* `claim_message` reserves a ledger row under a per-MSISDN advisory lock. A denied reservation suppresses the
  message as `FREQUENCY_CAP`.
* The dispatcher re-verifies the reservation after the rate-limiter wait and fails closed.
* Outcome mapping:
  * SENT → CONTACTED
  * FAILED_UNCONFIRMED and expired claims → AMBIGUOUS (counted until reconciled)
  * DEAD, transient retries and confirmed-not-sent → RELEASED
* Audience generation, the eligibility prefilter and run-start suppression exclude customers who are already
  at the cap.
* Legacy history is incomplete, so each legacy cooldown becomes a weight-2 hold ending when that cooldown
  ends. Staff compliance copies, OTP and transactional SMS are outside the ledger.
* Ledger rows are kept for 31 days (attribution).

**Message library** (`template_service`): templates with DRAFT/APPROVED/ARCHIVED status and immutable
versions (enforced by a DB trigger).
* Editing content creates a new version and returns the template to DRAFT.
* Every placeholder needs a fallback. `{{zone}}` is resolved per customer.
* Segments use GSM-7/UCS-2 (`campaigns/encoding.py`).
* A campaign variant binds an approved version id and a body snapshot. Each message stores `variant_key`
  and `template_version_id`, so history never changes.

**Campaign types** (`strategy_service`):
* GENERAL and LIFECYCLE: one variant.
* SMART: ordered rules over the registered attributes, plus one fallback. Overlaps are reported as
  conflicts in the preview.
* AB: deterministic `hashtextextended(msisdn:campaign)` buckets, with an optional holdout that is never
  messaged.
* SERIES: one step per run, at least `step_gap_days` apart. The series stops after its last step.

Intent is separate from type. `subscriber_policy` defaults to `EXCLUDE_SUBSCRIBED`.
`TARGET_ACTIVE_SUBSCRIBERS` requires product codes and is refused for ACQUISITION. A customer who
unsubscribes before dispatch is suppressed as `NOT_SUBSCRIBED`.

Rules may use only attributes that exist. Gender and age are listed as unavailable.

**Planner** (`plan_service`): a plan entry is a `schedules` row with `plan_id`, so the existing scheduler
executes it.
* Recurrence is NONE, WEEKLY or MONTHLY. A day past the end of the month falls on the month's last day.
* Each entry has a priority (lower runs first) and an optional `daily_target`, which scales the zone
  quotas.
* One approval covers the whole plan. It approves each entry campaign's current configuration and stores a
  hash over the plan, its entries and those configurations. Any material change invalidates the plan, and
  nothing in it executes until it is approved again.
* The calendar shows estimates, capacity, and warnings for frequency-cap pressure and double booking.

**Intelligence** (`analytics/intelligence_refresh.py` in worker-analytics every 5 min; `intelligence_service`):
* Bounded incremental projections, read with id or partition cursors from:
  * `subscription.opt_in_logs` / `churn_logs` / `subscription_usages`
  * `billing.icg_payments`
  * `chat.incoming_sms_logs`
* DND is only the operator-managed `dnd_lists` / `dnd_records`. Product opt-outs and cancellations are
  churn and never become DND. `customer.customers.dnd_enabled` and `customer.blacklists` are not read:
  no current AfyaCall service maintains `dnd_enabled`, and a blacklist entry is a subscription block that
  a self opt-in lifts.
* Lifecycle stage is derived per plan code.
* Attribution uses the **last confirmed (CONTACTED) touch** within `attribution_window_days` (default 7).
  Each source event is credited at most once (PK).
* Contacted, accepted, attributed and causal results are kept separate. Causal results come only from A/B
  experiments: intention-to-treat against holdout or control, with Wilson CIs and a Bonferroni-corrected
  z-test. INSUFFICIENT_DATA is returned below 200 per arm or 20 conversions.
* SENT means accepted by the gateway, never delivered or read: DLRs are disabled at the SMSC and the
  engine has no DLR consumer, callback, polling or table. Attribution starts at the send and needs no reply.
* Post-campaign churn is measured on the subscriber cohort at send: `contact_subscriptions` (0019) records,
  when a run starts dispatching, the products each about-to-be-messaged customer is subscribed to. Churn is
  attributed by last touch and broken down by product, churn type, day after send, variant, template and zone,
  with 1/3/7-day horizons, net movement and reactivations. It is post-campaign, not causal.
* No SMS-cost data exists, so cost and ROI are reported unavailable. Revenue is gross (no refunds recorded).
* Exports require `reports:export`. No MSISDN is ever returned.

**New alerts:** `frequency_cap_violation` (sent at once), `scheduled_execution_missed`,
`variant_assignment_mismatch`, `analytics_refresh_failing` and `attribution_inconsistency`.
