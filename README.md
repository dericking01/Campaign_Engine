# AfyaCall Campaign Engine

Production campaign management and execution platform, replacing the
manual TXT/CSV + `screen`-session process described in
`../AfyaCall_Campaign_Engine_Requirements_and_Architecture_v1.docx`.

See `docs/architecture.md` for the full design and `docs/decisions.md` for
confirmed decisions, corrections made during implementation, and open items
still needing business sign-off.

## Stack

PostgreSQL 18 (existing host instance, `campaign` schema) · Kafka · Redis ·
Python/FastAPI · Next.js/React/TypeScript · Docker · Nginx. Kannel (existing
host gateway) is a downstream target, never containerized here.

## First-time setup

1. **Bootstrap the database role/schema** (once, by a Postgres superuser):
   ```bash
   PG_SUPERUSER_HOST=192.168.1.11 PG_SUPERUSER_PORT=5432 PG_SUPERUSER_DB=afyacall \
   PG_SUPERUSER_USER=<superuser> PG_SUPERUSER_PASSWORD=<password> \
   CAMPAIGN_APP_DB_PASSWORD=<new random password> \
   bash deploy/scripts/bootstrap_db.sh
   ```
2. **Configure environment**:
   ```bash
   cp .env.example .env
   # fill in POSTGRES_PASSWORD (the campaign_app password from step 1),
   # KANNEL_USERNAME/PASSWORD, a random JWT_SECRET_KEY, and the
   # SUPER_USERNAME/EMAIL/PASSWORD/PHONE initial admin.
   ```
3. **Bring up the stack**:
   ```bash
   docker compose up -d --build
   ```
   This builds and starts: `redis`, `kafka` (KRaft), `kafka-init` (topic
   bootstrap), `migrate` (Alembic creates `campaign.*`, then
   `app.scripts.bootstrap` creates the SUPER_ADMIN and the SMS/IVR/DOCTOR
   `channel_configs` rows; both idempotent), `backend-api`,
   `frontend`, `nginx`, and 11 worker containers (Phase 1: stub loops that
   prove connectivity + heartbeat; real logic lands Phase 2 onward).
4. **Verify**:
   - `https://simba.afyacall.co.tz:5674/` — portal shell
   - `https://simba.afyacall.co.tz:5674/api/v1/health` — liveness
   - `https://simba.afyacall.co.tz:5674/api/v1/ready` — dependency status
   - `https://simba.afyacall.co.tz:5674/api/v1/docs` — OpenAPI docs

   `PORTAL_URL` (used in welcome / password-reset SMS) must include the port:
   `https://simba.afyacall.co.tz:5674`.

### New environments

Always let `migrate` build the `campaign` schema from empty. **Never** clone
an environment with a schema-only `pg_dump`: it copies every table but leaves
`campaign.alembic_version` empty and drops the seed rows migrations insert
(0007's roles), so Alembic tries to re-run 0001 and the app has no roles.
`migrations/env.py` now refuses to run in that state with an explanatory
error. If you hit it on a schema you've verified matches revision `<rev>`:
`alembic -x allow_unversioned=1 stamp <rev>`, re-insert that revision's seed
rows, then redeploy. To copy *data* between environments, dump schema and
data together (including `campaign.alembic_version`).

`app.scripts.seed` is dev/demo data only (default password, demo zones) and
refuses to run when `ENVIRONMENT=production`.

## Staging (isolated, synthetic data, mock gateway)

Use **only** the wrapper — it pins the project name and env file and refuses
to start if `.env.staging` points at anything production-like:

```bash
deploy/staging/stagingctl.sh init-env        # once: .env.staging with random staging-only secrets
deploy/staging/stagingctl.sh build && deploy/staging/stagingctl.sh up
deploy/staging/stagingctl.sh fixtures        # reproducible synthetic data + import files
deploy/staging/stagingctl.sh isolation-test  # must print ISOLATION: PASS
python3 deploy/staging/smoke_test.py         # end-to-end smoke tests against the mock
deploy/staging/stagingctl.sh otp 255799999001  # read a test OTP from the mock
deploy/staging/stagingctl.sh mock '{"mode":"http_503","count":5}'  # failure injection
deploy/staging/stagingctl.sh reset --yes     # wipe staging data
```

Portal: `http://127.0.0.1:5675` on the host (loopback only) — from a
workstation: `ssh -L 5675:127.0.0.1:5675 <user>@<host>`.
Full guide: `../reports/campaign-engine/PHASE_1_STAGING_ENVIRONMENT.md`.

## Operations

- Partition maintenance runs automatically in `worker-rotation`; manual:
  `docker compose exec worker-rotation python -m app.scripts.maintain_partitions [--dry-run|--check]`.
- Campaign-schema backup: `deploy/scripts/backup_campaign_schema.sh` (read-only, 0600 output).
- Secrets: `.env` / `.env.staging` must be mode `0600` and are never committed;
  `backend/.env` holds local-dev placeholders only.

## Local backend development (without Docker)

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env  # then edit; point REDIS_HOST/KAFKA_BOOTSTRAP_SERVERS
                       # at localhost or a running compose stack as needed
python -m alembic upgrade head
uvicorn app.main:app --reload
```

## Repository layout

```
backend/app/{core,models,schemas,api/routers,services,repositories,
             workers,kafka,redis,gateways,ingestion,audience,rotation,
             analytics,utils}
backend/migrations/      # Alembic — 0001 creates the full campaign schema
frontend/src/{app,components,services,types}
deploy/{nginx,docker,scripts}
deploy/staging/            # isolated staging: mock Kannel, fixtures, stagingctl.sh
docs/
```
