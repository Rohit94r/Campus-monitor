#!/usr/bin/env bash
# Back up everything stateful into a timestamped directory (or encrypted archive):
#   ./scripts/ops/backup.sh
# Contents of $BACKUP_DIR/campusface-<UTC timestamp>/ :
#   app.dump          pg_dump -Fc of the app database (persons, sightings, audit, embeddings, users)
#   compreface.dump   pg_dump -Fc of the CompreFace DB (only if the compreface profile is running)
#   minio.tar         mirror of the private snapshot/enrollment bucket
#   MANIFEST          sizes + sha256
# With BACKUP_ENCRYPT_PASSPHRASE set (.env), the directory is packed into <name>.tar.gpg (AES256) and
# a copy of .env is included. This data is BIOMETRIC: keep backups on encrypted disks / off-site encrypted.
# Rotation: backups older than BACKUP_KEEP_DAYS (default 14) are deleted.
# COMPOSE_MODE=dev for local stacks.
set -euo pipefail
# shellcheck source=scripts/ops/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need docker
require_env_file
umask 077

BACKUP_DIR="${BACKUP_DIR:-$(env_get BACKUP_DIR /var/backups/campusface)}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-$(env_get BACKUP_KEEP_DAYS 14)}"
PASS="${BACKUP_ENCRYPT_PASSPHRASE:-$(env_get BACKUP_ENCRYPT_PASSPHRASE)}"
PGUSER="$(env_get POSTGRES_USER campusface)"
PGDB="$(env_get POSTGRES_DB campusface)"

mkdir -p "$BACKUP_DIR" 2>/dev/null || true
if [ ! -w "$BACKUP_DIR" ]; then
  warn "$BACKUP_DIR not writable, falling back to $REPO_ROOT/backups"
  BACKUP_DIR="$REPO_ROOT/backups"; mkdir -p "$BACKUP_DIR"
fi

TS="$(date -u +%Y%m%dT%H%M%SZ)"
NAME="campusface-$TS"
OUT="$BACKUP_DIR/$NAME"
mkdir -p "$OUT"
cleanup_partial() {
  local rc=$?
  if [ $rc -ne 0 ]; then warn "backup failed, removing partial $OUT"; rm -rf "$OUT"; fi
  exit $rc
}
trap cleanup_partial EXIT

running() { local svcs; svcs="$(compose ps --status running --services 2>/dev/null || true)"; grep -qx "$1" <<<"$svcs"; }

running postgres || die "postgres is not running (docker compose ps)"
log "dumping app database ($PGDB)"
compose exec -T postgres pg_dump -U "$PGUSER" -d "$PGDB" -Fc --no-owner > "$OUT/app.dump"
[ -s "$OUT/app.dump" ] || die "app.dump is empty"

if running compreface-postgres-db; then
  log "dumping CompreFace database (frs)"
  compose exec -T compreface-postgres-db pg_dump -U postgres -d frs -Fc --no-owner > "$OUT/compreface.dump"
else
  log "CompreFace DB not running, skipping"
fi

if running minio; then
  log "mirroring MinIO bucket"
  compose run -T --rm --no-deps --entrypoint sh minio-init -c '
    set -e
    mc alias set local http://minio:9000 "$MINIO_ACCESS_KEY" "$MINIO_SECRET_KEY" >&2
    mkdir -p /tmp/mirror
    mc mirror --overwrite "local/${MINIO_BUCKET:-campusface}" /tmp/mirror >&2
    tar -C /tmp/mirror -cf - .
  ' > "$OUT/minio.tar"
else
  warn "minio not running, bucket not backed up"
fi

if [ -n "$PASS" ]; then cp "$REPO_ROOT/.env" "$OUT/env.backup"; fi

( cd "$OUT" && for f in *; do printf '%s  %s bytes  sha256=%s\n' "$f" "$(wc -c < "$f" | tr -d ' ')" "$( (sha256sum "$f" 2>/dev/null || shasum -a 256 "$f") | cut -d' ' -f1)"; done > MANIFEST )

if [ -n "$PASS" ]; then
  need gpg
  log "encrypting archive (AES256)"
  tar -C "$BACKUP_DIR" -cf - "$NAME" \
    | gpg --batch --yes --symmetric --cipher-algo AES256 --pinentry-mode loopback --passphrase "$PASS" \
          -o "$BACKUP_DIR/$NAME.tar.gpg"
  rm -rf "$OUT"
  RESULT="$BACKUP_DIR/$NAME.tar.gpg"
else
  warn "BACKUP_ENCRYPT_PASSPHRASE not set: backup is stored UNENCRYPTED (relies on disk permissions 0700)"
  RESULT="$OUT"
fi
trap - EXIT

if [ "${KEEP_DAYS:-0}" -gt 0 ]; then
  find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -name 'campusface-*' -mtime "+$KEEP_DAYS" -exec rm -rf {} + || true
fi
log "backup complete: $RESULT"
