#!/usr/bin/env bash
# Restore from a backup made by backup.sh. DESTRUCTIVE: replaces the app DB (and CompreFace DB / MinIO
# bucket contents when present in the backup).
#   ./scripts/ops/restore.sh <backup dir | campusface-*.tar.gpg> [--yes] [--with-compreface]
# Encrypted archives need BACKUP_ENCRYPT_PASSPHRASE (env or .env). Test on a scratch VPS regularly.
set -euo pipefail
# shellcheck source=scripts/ops/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need docker
require_env_file

SRC="${1:-}"; YES=0; WITH_CF=0
for a in "${@:2}"; do
  case "$a" in --yes) YES=1 ;; --with-compreface) WITH_CF=1 ;; esac
done
[ -n "$SRC" ] || die "usage: restore.sh <backup dir | archive.tar.gpg> [--yes] [--with-compreface]"
[ -e "$SRC" ] || die "not found: $SRC"

PGUSER="$(env_get POSTGRES_USER campusface)"
PGDB="$(env_get POSTGRES_DB campusface)"
WORK=""
cleanup() { [ -n "$WORK" ] && rm -rf "$WORK"; }
trap cleanup EXIT

if [ -d "$SRC" ]; then
  DIR="$SRC"
else
  need gpg
  PASS="${BACKUP_ENCRYPT_PASSPHRASE:-$(env_get BACKUP_ENCRYPT_PASSPHRASE)}"
  [ -n "$PASS" ] || die "archive is encrypted: set BACKUP_ENCRYPT_PASSPHRASE"
  WORK="$(mktemp -d)"
  umask 077
  gpg --batch --yes --decrypt --pinentry-mode loopback --passphrase "$PASS" "$SRC" | tar -C "$WORK" -xf -
  DIR="$(find "$WORK" -mindepth 1 -maxdepth 1 -type d | head -n1)"
fi
[ -f "$DIR/app.dump" ] || die "$DIR/app.dump missing: not a CampusFace backup"
log "backup contents:"; cat "$DIR/MANIFEST" 2>/dev/null || ls -l "$DIR"

if [ "$YES" -ne 1 ]; then
  printf 'This will OVERWRITE current data. Type "restore" to continue: '
  read -r ans; [ "$ans" = "restore" ] || die "aborted"
fi

log "stopping application services"
compose stop gateway frontend backend worker rq-worker 2>/dev/null || true

log "starting data stores"
compose up -d --wait postgres redis minio

log "restoring app database"
compose exec -T postgres pg_restore -U "$PGUSER" -d "$PGDB" --clean --if-exists --no-owner --no-privileges < "$DIR/app.dump" \
  || warn "pg_restore reported errors (often harmless 'does not exist' notices on --clean); verify below"

if [ -f "$DIR/minio.tar" ]; then
  log "restoring MinIO bucket"
  compose run -T --rm --no-deps -i --entrypoint sh minio-init -c '
    set -e
    mkdir -p /tmp/mirror
    tar -C /tmp/mirror -xf -
    mc alias set local http://minio:9000 "$MINIO_ACCESS_KEY" "$MINIO_SECRET_KEY" >&2
    mc mb --ignore-existing "local/${MINIO_BUCKET:-campusface}" >&2
    mc mirror --overwrite /tmp/mirror "local/${MINIO_BUCKET:-campusface}" >&2
  ' < "$DIR/minio.tar"
fi

if [ -f "$DIR/compreface.dump" ] && [ "$WITH_CF" -ne 1 ]; then
  warn "backup contains compreface.dump but --with-compreface was not given: skipping CompreFace restore"
elif [ -f "$DIR/compreface.dump" ]; then
  log "restoring CompreFace database"
  compose --profile compreface stop compreface-api compreface-admin compreface-fe 2>/dev/null || true
  compose --profile compreface up -d --wait compreface-postgres-db
  compose exec -T compreface-postgres-db pg_restore -U postgres -d frs --clean --if-exists --no-owner < "$DIR/compreface.dump" \
    || warn "CompreFace pg_restore reported errors; check the CompreFace UI"
fi

log "starting full stack (migrations run automatically)"
compose up -d
log "row counts after restore:"
compose exec -T postgres psql -U "$PGUSER" -d "$PGDB" -Atc \
  "select 'persons',count(*) from persons union all select 'sightings',count(*) from sightings union all select 'users',count(*) from users" || true
log "restore complete. Run ./scripts/ops/healthcheck.sh"
