#!/usr/bin/env bash
# Deploy / upgrade the production stack on the VPS (run from anywhere inside the repo):
#   ./scripts/ops/deploy.sh [--pull] [--no-build] [--skip-backup]
#     --pull         git pull --ff-only first
#     --no-build     do not rebuild images (use after `docker compose pull`)
#     --skip-backup  do not take a pre-upgrade backup (first deploy has nothing to back up)
# Steps: preflight -> (backup) -> build -> up -d (migrate one-shot runs automatically) -> wait healthy -> healthcheck.
# COMPOSE_MODE=dev runs the same flow against docker-compose.yml only.
set -euo pipefail
# shellcheck source=scripts/ops/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

PULL=0; BUILD=1; BACKUP=1
for a in "$@"; do
  case "$a" in
    --pull) PULL=1 ;;
    --no-build) BUILD=0 ;;
    --skip-backup) BACKUP=0 ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) die "unknown option: $a" ;;
  esac
done

need docker
require_env_file
if [ "${COMPOSE_MODE:-prod}" = "prod" ]; then
  [ -n "$(env_get DOMAIN)" ] && [ "$(env_get DOMAIN)" != "localhost" ] || die "set DOMAIN in .env to your public hostname"
  if grep -qE '^[A-Z_]+=CHANGE_ME' "$REPO_ROOT/.env"; then
    grep -nE '^[A-Z_]+=CHANGE_ME' "$REPO_ROOT/.env" | sed 's/=.*/=.../' >&2
    die "unreplaced CHANGE_ME secrets in .env (run scripts/gen-env.sh on a fresh checkout)"
  fi
  if [ "$(env_get RECOGNITION_ENGINE)" = "compreface" ] && [ -z "$(env_get COMPREFACE_RECOGNITION_API_KEY)" ]; then
    warn "RECOGNITION_ENGINE=compreface but COMPREFACE_RECOGNITION_API_KEY is empty: recognition will report degraded until you create the key (docs/deployment-vps.md step 8)"
  fi
fi
[ -f "$REPO_ROOT/models/face_recognition_sface_2021dec.onnx" ] || {
  log "ONNX models missing, fetching (needed by the opencv_sface engine and the worker detector)"
  "$OPS_DIR/fetch_models.sh"
}

if [ "$PULL" -eq 1 ]; then
  log "git pull --ff-only"
  git pull --ff-only
fi

RUNNING_SVCS="$(compose ps --status running --services 2>/dev/null || true)"
if [ "$BACKUP" -eq 1 ] && grep -qx postgres <<<"$RUNNING_SVCS"; then
  log "pre-upgrade backup"
  "$OPS_DIR/backup.sh" || die "backup failed; aborting upgrade (use --skip-backup to override)"
fi

if [ "$BUILD" -eq 1 ]; then
  log "building images"
  compose build --pull
fi

log "starting stack (migrate + minio-init one-shots run first)"
compose up -d --remove-orphans

log "waiting for services to become healthy (up to 5 min)"
deadline=$(( $(date +%s) + 300 ))
while :; do
  bad="$(compose ps --format '{{.Service}} {{.Status}}' | grep -E 'unhealthy|starting|Restarting|Exited \([1-9]' || true)"
  [ -z "$bad" ] && break
  if [ "$(date +%s)" -ge "$deadline" ]; then
    printf '%s\n' "$bad" >&2
    compose ps
    die "stack not healthy in time; inspect with: docker compose logs --tail=100 <service>"
  fi
  sleep 5
done

log "stack healthy; running smoke checks"
"$OPS_DIR/healthcheck.sh"
log "deploy complete"
