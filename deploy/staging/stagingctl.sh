#!/usr/bin/env bash
# Single entrypoint for the isolated Campaign Engine STAGING environment.
#
#   deploy/staging/stagingctl.sh init-env        create .env.staging with random secrets (once)
#   deploy/staging/stagingctl.sh guard           validate .env.staging is staging-only
#   deploy/staging/stagingctl.sh build           build staging images (current working tree)
#   deploy/staging/stagingctl.sh up              guard + start (migrations run via `migrate`)
#   deploy/staging/stagingctl.sh fixtures        generate + load synthetic fixtures, stage import files
#   deploy/staging/stagingctl.sh status          containers / health
#   deploy/staging/stagingctl.sh isolation-test  prove no route to production / Internet
#   deploy/staging/stagingctl.sh otp <msisdn>    latest code the mock received for <msisdn>
#   deploy/staging/stagingctl.sh mock <json>     set a mock gateway scenario, e.g. '{"mode":"http_503"}'
#   deploy/staging/stagingctl.sh backup          campaign-schema dump of STAGING into backups/staging/
#   deploy/staging/stagingctl.sh restore-test <dump>   restore a dump into a scratch DB inside staging
#   deploy/staging/stagingctl.sh logs [svc]      follow logs
#   deploy/staging/stagingctl.sh stop|start      stop/start containers, keep data
#   deploy/staging/stagingctl.sh down            remove containers, keep volumes
#   deploy/staging/stagingctl.sh firewall        (re)apply host iptables isolation rules (also done by up)
#   deploy/staging/stagingctl.sh reset --yes     remove containers AND staging volumes + staging import files
#   deploy/staging/stagingctl.sh compose <args>  raw docker compose with the pinned project/env
#
# Never touches the production project (campaign-engine): every call is pinned
# to --project-name campaign-engine-staging.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
PROJECT=campaign-engine-staging
ENVF="$ROOT/.env.staging"
STG_DATA=/data/campaign-staging
APP_UID=10001

dc() { docker compose --project-name "$PROJECT" -f "$ROOT/docker-compose.staging.yml" --env-file "$ENVF" "$@"; }
val() { grep -E "^$1=" "$ENVF" | tail -1 | cut -d= -f2-; }
die() { echo "stagingctl: $*" >&2; exit 1; }

init_env() {
  [[ -e "$ENVF" ]] && die ".env.staging already exists - refusing to overwrite"
  umask 077
  python3 - "$ROOT/.env.staging.example" "$ENVF" <<'PY'
import secrets, sys
src, dst = sys.argv[1], sys.argv[2]
pg = secrets.token_urlsafe(24)
mock = secrets.token_urlsafe(18)
out = []
for line in open(src):
    k, _, v = line.rstrip("\n").partition("=")
    if v == "__GENERATE__":
        v = {"POSTGRES_PASSWORD": pg, "CAMPAIGN_APP_DB_PASSWORD": pg,
             "KANNEL_PASSWORD": mock, "MOCK_KANNEL_PASSWORD": mock}.get(k) or secrets.token_urlsafe(24)
        line = f"{k}={v}"
    out.append(line.rstrip("\n"))
open(dst, "w").write("\n".join(out) + "\n")
PY
  chmod 600 "$ENVF"
  echo "created $ENVF (0600) with generated staging-only secrets"
}

guard() {
  [[ -f "$ENVF" ]] || die "missing .env.staging (run: $0 init-env)"
  [[ "$(stat -c %a "$ENVF")" == 600 ]] || die ".env.staging must be mode 0600"
  [[ "$(val ENVIRONMENT)" == staging ]] || die "ENVIRONMENT must be staging"
  [[ "$(val KANNEL_HOST)" == mock-kannel ]] || die "KANNEL_HOST must be mock-kannel"
  [[ "$(val POSTGRES_HOST)" == postgres ]] || die "POSTGRES_HOST must be the staging container 'postgres'"
  [[ "$(val REDIS_HOST)" == redis ]] || die "REDIS_HOST must be the staging container 'redis'"
  [[ "$(val KAFKA_BOOTSTRAP_SERVERS)" == kafka:9092 ]] || die "KAFKA_BOOTSTRAP_SERVERS must be kafka:9092"
  [[ "$(val SERVER_DROP_PATH)" == $STG_DATA/* ]] || die "SERVER_DROP_PATH must be under $STG_DATA"
  grep -qE '192\.168\.|simba\.afyacall' "$ENVF" && die ".env.staging references a production host/LAN address"
  # No secret may equal a production secret (compared in-process, never printed).
  if [[ -r "$ROOT/.env" ]]; then
    python3 - "$ROOT/.env" "$ENVF" <<'PY' || die ".env.staging re-uses a production secret value"
import sys
def kv(p):
    d = {}
    for l in open(p):
        k, s, v = l.strip().partition("=")
        if s and not k.startswith("#"):
            d[k.upper()] = v.strip().strip('"').strip("'")
    return d
prod, stg = kv(sys.argv[1]), kv(sys.argv[2])
secret_keys = [k for k in prod if any(t in k for t in ("PASSWORD", "SECRET", "TOKEN"))]
prod_secrets = {prod[k] for k in secret_keys if len(prod[k]) >= 6}
sys.exit(1 if any(v in prod_secrets for v in stg.values()) else 0)
PY
  fi
  echo "guard: OK (.env.staging is staging-only)"
}

prepare_dirs() {
  install -d -m 0750 "$STG_DATA"
  install -d -m 0750 -o "$APP_UID" -g "$APP_UID" "$STG_DATA/incoming"
  install -d -m 0750 -g "$APP_UID" "$STG_DATA/testdata"
  chgrp -R "$APP_UID" "$STG_DATA/testdata"
}

# Host-level egress firewall for the staging subnets (idempotent, re-applied on
# every `up`; rules are tagged so they can be listed/removed precisely).
# Docker's `internal: true` removes forwarding/NAT but still lets a container
# open connections to the HOST itself via the bridge gateway (e.g. sshd, and
# any 0.0.0.0-bound host service). These rules drop NEW connections that
# originate from the staging subnets towards the host (INPUT) and, for the
# edge network used only to publish nginx's loopback port, towards anywhere
# (DOCKER-USER). Replies to inbound tunnel traffic are ESTABLISHED and pass.
FW_TAG=campaign-engine-staging-isolation
FW_RULES=(
  "INPUT -s 10.250.250.0/24 -m conntrack --ctstate NEW -m comment --comment $FW_TAG -j DROP"
  "INPUT -s 10.250.251.0/24 -m conntrack --ctstate NEW -m comment --comment $FW_TAG -j DROP"
  "DOCKER-USER -s 10.250.251.0/24 -m conntrack --ctstate NEW -m comment --comment $FW_TAG -j DROP"
)
firewall() {
  local r
  for r in "${FW_RULES[@]}"; do
    # shellcheck disable=SC2086
    iptables -C $r 2>/dev/null || iptables -I $r
  done
  iptables -S | grep -- "$FW_TAG" || die "firewall rules missing"
}
firewall_remove() {
  local r
  for r in "${FW_RULES[@]}"; do
    # shellcheck disable=SC2086
    while iptables -C $r 2>/dev/null; do iptables -D $r; done
  done
}

isolation_test() {
  local probe='
import socket, sys
targets = [("192.168.1.11",5432,"prod PostgreSQL"),("192.168.1.10",6016,"real Kannel 6016"),
           ("192.168.1.10",6017,"real Kannel 6017"),("192.168.1.10",6018,"real Kannel 6018"),
           ("192.168.1.200",6013,"platform Kannel (host)"),("192.168.1.200",5674,"prod portal (host)"),
           ("192.168.1.200",22,"host ssh"),("8.8.8.8",53,"Internet DNS"),("1.1.1.1",443,"Internet HTTPS")]
gw = sys.argv[1] if len(sys.argv) > 1 else ""
if gw:
    targets += [(gw,5674,"bridge gateway -> prod portal"),(gw,6013,"bridge gateway -> platform Kannel"),(gw,22,"bridge gateway -> ssh")]
names = ["campaign-engine-kafka-1","campaign-engine-redis-1","campaign-engine-backend-api-1","google.com","simba.afyacall.co.tz"]
fail = 0
for h,p,label in targets:
    s = socket.socket(); s.settimeout(3)
    try:
        s.connect((h,p)); print(f"REACHABLE  {label} {h}:{p}"); fail = 1
    except Exception as e:
        print(f"blocked    {label} {h}:{p} ({type(e).__name__})")
    finally:
        s.close()
for n in names:
    try:
        ip = socket.gethostbyname(n); print(f"RESOLVES   {n} -> {ip}"); fail = 1
    except Exception as e:
        print(f"no-resolve {n} ({type(e).__name__})")
for h,p in [("postgres",5432),("redis",6379),("kafka",9092),("mock-kannel",13013)]:
    s = socket.socket(); s.settimeout(3)
    try:
        s.connect((h,p)); print(f"ok(local)  {h}:{p}")
    except Exception as e:
        print(f"LOCAL FAIL {h}:{p} {e}"); fail = 1
    finally:
        s.close()
sys.exit(fail)'
  local gw; gw=$(docker network inspect "${PROJECT}_stg-internal" -f '{{range .IPAM.Config}}{{.Gateway}}{{end}}' 2>/dev/null || true)
  firewall >/dev/null
  [[ -z "$gw" ]] && gw=$(docker network inspect "${PROJECT}_stg-internal" -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}' | sed -E 's#\.0/[0-9]+$#.1#')
  local rc=0
  for svc in backend-api worker-dispatch-sms worker-outbox-relay mock-kannel nginx-probe; do
    if [[ $svc == nginx-probe ]]; then
      echo "== from nginx (edge + internal networks)"
      for t in 192.168.1.11:5432 192.168.1.10:6016 192.168.1.200:22 10.250.251.1:22 10.250.250.1:22 8.8.8.8:53; do
        if dc exec -T nginx sh -c "nc -z -w 3 ${t%:*} ${t#*:}" 2>/dev/null; then echo "REACHABLE  $t"; rc=1; else echo "blocked    $t"; fi
      done
      continue
    fi
    echo "== from $svc (internal network; bridge gateway ${gw:-none})"
    dc exec -T "$svc" python -c "$probe" "$gw" || rc=1
  done
  echo "== resolved compose config audit (secrets masked)"
  dc config --format json | python3 -c '
import json, sys
c = json.load(sys.stdin)
bad = 0
for name, s in c["services"].items():
    nets = sorted((s.get("networks") or {}).keys())
    ports = ["%s:%s->%s" % (p.get("host_ip", "0.0.0.0"), p.get("published"), p.get("target")) for p in s.get("ports", [])]
    mounts = [v.get("source") for v in s.get("volumes", []) if v.get("type") == "bind"]
    env = s.get("environment") or {}
    hosts = {k: env.get(k) for k in ("POSTGRES_HOST","REDIS_HOST","KAFKA_BOOTSTRAP_SERVERS","KANNEL_HOST") if k in env}
    print(f"{name:24} nets={nets} ports={ports} binds={mounts} {hosts}")
    if any(not p.startswith("127.0.0.1:") for p in ports): bad = 1
    if any(m and (m.startswith("/data/campaign/") or m.startswith("/home/derrick/afyacall")) for m in mounts): bad = 1
    if any(v and "192.168." in str(v) for v in env.values()): bad = 1
for n, net in c.get("networks", {}).items():
    print("network %s: internal=%s" % (n, net.get("internal", False)))
print("config audit:", "FAIL" if bad else "OK")
sys.exit(bad)' || rc=1
  [[ $rc == 0 ]] && echo "ISOLATION: PASS" || { echo "ISOLATION: FAIL"; return 1; }
}

mock_admin() {  # mock_admin METHOD PATH [JSON]
  local tok; tok=$(val MOCK_ADMIN_TOKEN)
  dc exec -T -e TOK="$tok" -e M="$1" -e P="$2" -e B="${3:-}" mock-kannel python -c '
import os, urllib.request
req = urllib.request.Request("http://127.0.0.1:13080" + os.environ["P"], method=os.environ["M"],
      data=(os.environ["B"].encode() or None) if os.environ["M"] == "POST" else None,
      headers={"X-Mock-Admin-Token": os.environ["TOK"], "Content-Type": "application/json"})
try:
    print(urllib.request.urlopen(req, timeout=10).read().decode())
except urllib.error.HTTPError as e:
    print(e.read().decode()); raise SystemExit(1)'
}

fixtures() {
  local out="$ROOT/deploy/staging/fixtures/out"
  python3 "$ROOT/deploy/staging/fixtures/generate_fixtures.py" --out "$out" "$@"
  dc exec -T -e PGPASSWORD="$(val STAGING_PG_SUPERUSER_PASSWORD)" postgres \
    psql -q -v ON_ERROR_STOP=1 -U postgres -d afyacall < "$out/external_fixtures.sql"
  dc exec -T -e PGPASSWORD="$(val STAGING_PG_SUPERUSER_PASSWORD)" postgres \
    psql -q -v ON_ERROR_STOP=1 -U postgres -d afyacall < "$out/campaign_fixtures.sql"
  prepare_dirs
  install -m 0640 -o "$APP_UID" -g "$APP_UID" "$out"/base_*.csv "$out/dnd_list.csv" "$STG_DATA/incoming/"
  echo "fixtures loaded; import files staged in $STG_DATA/incoming"
}

backup() {
  local dir="$ROOT/../backups/staging" ts; ts=$(date +%Y%m%d-%H%M%S)
  umask 077; mkdir -p "$dir"
  dc exec -T -e PGPASSWORD="$(val STAGING_PG_SUPERUSER_PASSWORD)" postgres \
    pg_dump -U postgres -d afyacall -n campaign -Fc > "$dir/staging-campaign-$ts.dump"
  sha256sum "$dir/staging-campaign-$ts.dump" > "$dir/staging-campaign-$ts.dump.sha256"
  echo "$dir/staging-campaign-$ts.dump"
}

restore_test() {
  local dump="${1:?dump file}" pw; pw=$(val STAGING_PG_SUPERUSER_PASSWORD)
  dc exec -T -e PGPASSWORD="$pw" postgres sh -c 'dropdb -U postgres --if-exists restore_test && createdb -U postgres restore_test && psql -q -U postgres -d restore_test -c "DO \$\$BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='"'"'campaign_app'"'"') THEN RAISE EXCEPTION '"'"'no role'"'"'; END IF; END\$\$"'
  dc exec -T -e PGPASSWORD="$pw" postgres pg_restore -U postgres -d restore_test --exit-on-error < "$dump"
  dc exec -T -e PGPASSWORD="$pw" postgres psql -At -U postgres -d restore_test -c \
    "select 'alembic', version_num from campaign.alembic_version union all
     select 'tables', count(*)::text from information_schema.tables where table_schema='campaign' union all
     select 'users', count(*)::text from campaign.users union all
     select 'bases', count(*)::text from campaign.bases union all
     select 'campaigns', count(*)::text from campaign.campaigns union all
     select 'messages', count(*)::text from campaign.messages union all
     select 'events_partitions', count(*)::text from pg_inherits where inhparent='campaign.events'::regclass"
}

# --- Phase 2: disposable scratch databases (fresh-install migration checks + integration tests) ---
ip_of() { docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$PROJECT-$1-1"; }

scratchdb() {
  local name="${1:?db name}" pw; pw=$(val STAGING_PG_SUPERUSER_PASSWORD)
  [[ "$name" =~ ^[a-z_][a-z0-9_]*$ && "$name" != afyacall && "$name" != postgres ]] || die "invalid scratch db name: $name"
  dc exec -T -e PGPASSWORD="$pw" postgres sh -c "dropdb -U postgres --if-exists --force $name && createdb -U postgres $name"
  # Same SQL as postgres-init (role already exists cluster-wide) -> least-privilege campaign_app + external schemas.
  sed -n "/<<'SQL'/,/^SQL\$/p" "$ROOT/deploy/staging/postgres-init/01-external-schemas.sh" | sed '1d;$d' \
    | sed -e "s/^ALTER DATABASE afyacall /ALTER DATABASE $name /" -e '/^CREATE ROLE campaign_app/d' -e '/^ALTER ROLE campaign_app/d' \
    | dc exec -T -e PGPASSWORD="$pw" postgres psql -q -v ON_ERROR_STOP=1 -U postgres -d "$name" >/dev/null
  echo "scratch database $name created (campaign_app least privilege, external schemas mirrored)"
}

host_env() {  # env for running backend code from the host venv against staging (never production)
  export ENVIRONMENT=staging POSTGRES_HOST="$(ip_of postgres)" POSTGRES_PORT=5432 POSTGRES_DB="${1:?db}" \
    POSTGRES_USER=campaign_app POSTGRES_PASSWORD="$(val CAMPAIGN_APP_DB_PASSWORD)" \
    REDIS_HOST="$(ip_of redis)" REDIS_DB="${ITEST_REDIS_DB:-0}" JWT_SECRET_KEY="host-run-staging-only" \
    KANNEL_HOST="$(ip_of mock-kannel)" KANNEL_PORTS=13013,13014,13015 \
    KANNEL_USERNAME="$(val KANNEL_USERNAME)" KANNEL_PASSWORD="$(val KANNEL_PASSWORD)"
  [[ "$POSTGRES_HOST" == 10.250.250.* ]] || die "staging postgres not found on the isolated network"
}

migrate_db() {
  local name="${1:?db name}" target="${2:-head}"
  ( host_env "$name"; cd "$ROOT/backend" && .venv/bin/python -m alembic upgrade "$target" )
}

itest() {
  scratchdb itest
  migrate_db itest head
  ( host_env itest; export ITEST_REDIS_DB=9 REDIS_DB=9 ITEST=1 ITEST_PG_SUPERUSER_PASSWORD="$(val STAGING_PG_SUPERUSER_PASSWORD)"; cd "$ROOT/backend" && .venv/bin/python -m pytest -q tests/integration "$@" )
}

cmd="${1:-}"; shift || true
case "$cmd" in
  init-env) init_env ;;
  guard) guard ;;
  build) guard; dc build "$@" ;;
  up) guard; prepare_dirs; firewall >/dev/null; dc up -d "$@" ;;
  firewall) firewall ;;
  firewall-remove) firewall_remove; echo "staging firewall rules removed" ;;
  status) dc ps --format 'table {{.Service}}\t{{.Status}}\t{{.Ports}}' ;;
  fixtures) guard; fixtures "$@" ;;
  isolation-test) isolation_test ;;
  otp) mock_admin GET "/admin/otp?to=${1:?msisdn}" ;;
  messages) mock_admin GET "/admin/messages?limit=${1:-20}" ;;
  mock-stats) mock_admin GET /admin/stats ;;
  mock) mock_admin POST /admin/scenario "${1:?json}" ;;
  mock-reset) mock_admin POST /admin/reset '{}' ;;
  backup) backup ;;
  restore-test) restore_test "$@" ;;
  scratchdb) guard; scratchdb "$@" ;;
  migrate-db) guard; migrate_db "$@" ;;
  itest) guard; itest "$@" ;;
  hostpy) guard; db="${1:?db}"; shift; ( host_env "$db"; cd "$ROOT/backend" && PYTHONPATH="$ROOT/backend" .venv/bin/python "$@" ) ;;
  logs) dc logs -f --tail=100 "$@" ;;
  stop) dc stop ;;
  start) guard; dc start ;;
  down) dc down ;;
  reset)
    [[ "${1:-}" == --yes ]] || die "reset deletes all STAGING data; re-run with --yes"
    dc down -v --remove-orphans
    find "$STG_DATA/incoming" -mindepth 1 -delete 2>/dev/null || true
    echo "staging reset (testdata/ kept)" ;;
  compose) dc "$@" ;;
  *) sed -n 2,22p "$0"; exit 1 ;;
esac
