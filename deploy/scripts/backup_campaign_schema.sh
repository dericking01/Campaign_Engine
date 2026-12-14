#!/usr/bin/env bash
# Campaign Engine backup: campaign schema (structure + data, incl. users,
# roles/permissions, Alembic version) + deployment configuration.
#
#   deploy/scripts/backup_campaign_schema.sh [BACKUP_ROOT]
#   (default BACKUP_ROOT=/home/derrick/AfyaForge/backups/campaign-engine)
#
# - READ-ONLY against PostgreSQL: pg_dump in a default_transaction_read_only
#   session, run from the postgres:18-alpine image (client matches server 18.x).
# - Credentials are read from the production .env and passed via a temporary
#   env-file (0600, removed on exit) - never on the command line, never echoed.
# - Output directory and files are 0700/0600. Config copies include .env, so
#   treat the backup directory as secret material.
# - Scope: ONLY the campaign schema. The shared AfyaCall database (other
#   schemas) is owned by the DB team and is NOT covered here - see
#   reports/.../PHASE_1_INFRASTRUCTURE_RESTORATION.md "Backups".
#
# Restore (never into the live production DB without an approved runbook):
#   createdb target; create roles campaign_app (and replicator, referenced by
#   grants) OR pass --no-acl; then
#   pg_restore -d target --exit-on-error <dump>; alembic current -> must print 0010 (head) or later.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DEST_ROOT="${1:-/home/derrick/AfyaForge/backups/campaign-engine}"
TS="$(date +%Y%m%d-%H%M%S)"
DEST="$DEST_ROOT/$TS"
umask 077
mkdir -p "$DEST"

ENVTMP="$(mktemp)"
trap 'rm -f "$ENVTMP"' EXIT
grep -E '^POSTGRES_(HOST|PORT|DB|USER|PASSWORD)=' "$ROOT/.env" | sed -E \
  's/^POSTGRES_HOST=/PGHOST=/; s/^POSTGRES_PORT=/PGPORT=/; s/^POSTGRES_DB=/PGDATABASE=/; s/^POSTGRES_USER=/PGUSER=/; s/^POSTGRES_PASSWORD=/PGPASSWORD=/' > "$ENVTMP"

run_pg() {
  docker run --rm -i --network host --env-file "$ENVTMP" \
    -e PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=1800000" \
    -e PGCONNECT_TIMEOUT=10 postgres:18-alpine "$@"
}

run_pg pg_dump -n campaign -Fc > "$DEST/campaign-schema.dump"
run_pg psql -X -At -c "select version_num from campaign.alembic_version" > "$DEST/alembic_version.txt"
run_pg psql -X -At -c "select 'users', count(*) from campaign.users union all select 'roles', count(*) from campaign.roles union all select 'campaigns', count(*) from campaign.campaigns union all select 'messages', count(*) from campaign.messages union all select 'events_unpublished', count(*) from campaign.events where published_at is null" > "$DEST/row_counts.txt"

mkdir -p "$DEST/config"
cp -p "$ROOT/docker-compose.yml" "$ROOT/.env" "$ROOT/deploy/nginx/simba.afyacall.co.tz.conf" "$DEST/config/"
git -C "$ROOT" rev-parse HEAD > "$DEST/config/git_head.txt"
docker ps -a --filter label=com.docker.compose.project=campaign-engine \
  --format '{{.Names}} {{.Image}} {{.Status}}' > "$DEST/config/containers.txt"
for c in $(docker ps -a --filter label=com.docker.compose.project=campaign-engine --format '{{.Names}}'); do
  echo "$c $(docker inspect -f '{{.Image}}' "$c")"
done > "$DEST/config/image_ids.txt"

docker run --rm -i postgres:18-alpine pg_restore -l < "$DEST/campaign-schema.dump" > "$DEST/campaign-schema.toc"
( cd "$DEST" && sha256sum campaign-schema.dump alembic_version.txt config/* > SHA256SUMS )
chmod -R go-rwx "$DEST"
echo "backup: $DEST (alembic $(cat "$DEST/alembic_version.txt"), $(grep -c 'TABLE DATA' "$DEST/campaign-schema.toc") table-data entries)"
