#!/usr/bin/env bash
# Automated campaign-schema backup WITH a verified restoration (Phase 4).
#
#   deploy/scripts/backup_and_verify.sh [BACKUP_ROOT] [KEEP_DAYS]
#
# 1. backup_campaign_schema.sh (read-only pg_dump of the campaign schema)
# 2. restores the dump into a throw-away postgres:18 container (no network,
#    never the live database) with --no-owner --no-acl, and checks the Alembic
#    revision and row counts match the source counts taken at backup time
# 3. writes VERIFIED (or VERIFY_FAILED) into the backup directory, prunes
#    backups older than KEEP_DAYS (default 14; only directories created by
#    this script's naming scheme), exits non-zero on any failure so the
#    timer/cron surfaces it.
#
# Schedule (install needs approval - see deploy/systemd/):
#   campaign-backup.timer -> daily 02:30 Africa/Dar_es_Salaam
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST_ROOT="${1:-/home/derrick/AfyaForge/backups/campaign-engine}"
KEEP_DAYS="${2:-14}"

out="$("$HERE/backup_campaign_schema.sh" "$DEST_ROOT")"
echo "$out"
DEST="$(echo "$out" | sed -nE 's/^backup: ([^ ]+) .*/\1/p')"
[ -d "$DEST" ] || { echo "backup directory not found"; exit 1; }

NAME="campaign-restore-verify-$$"
PW="$(head -c 24 /dev/urandom | base64 | tr -dc A-Za-z0-9)"
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT
docker run -d --rm --name "$NAME" --network none -e POSTGRES_PASSWORD="$PW" postgres:18-alpine >/dev/null
for _ in $(seq 1 60); do docker exec "$NAME" pg_isready -U postgres -q && break; sleep 1; done
docker exec "$NAME" createdb -U postgres verify
docker exec -i "$NAME" pg_restore -U postgres -d verify --no-owner --no-acl --exit-on-error < "$DEST/campaign-schema.dump"
q() { docker exec "$NAME" psql -X -At -U postgres -d verify -c "$1"; }
got_rev="$(q 'select version_num from campaign.alembic_version')"
want_rev="$(cat "$DEST/alembic_version.txt")"
got_counts="$(q "select 'users', count(*) from campaign.users union all select 'roles', count(*) from campaign.roles union all select 'campaigns', count(*) from campaign.campaigns union all select 'messages', count(*) from campaign.messages")"
want_counts="$(grep -E '^(users|roles|campaigns|messages)\|' "$DEST/row_counts.txt")"
if [ "$got_rev" = "$want_rev" ] && [ "$got_counts" = "$want_counts" ]; then
  { echo "verified_at=$(date -Is)"; echo "alembic=$got_rev"; echo "$got_counts"; } > "$DEST/VERIFIED"
  echo "restore verified: alembic $got_rev"
else
  { echo "rev $got_rev vs $want_rev"; echo "$got_counts"; echo "--- expected"; echo "$want_counts"; } > "$DEST/VERIFY_FAILED"
  echo "RESTORE VERIFICATION FAILED"; exit 2
fi

# Prune: only timestamped backup directories older than KEEP_DAYS.
find "$DEST_ROOT" -mindepth 1 -maxdepth 1 -type d -regextype posix-extended \
  -regex '.*/[0-9]{8}-[0-9]{6}' -mtime "+$KEEP_DAYS" -print -exec rm -rf {} +
