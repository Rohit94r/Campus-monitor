#!/usr/bin/env bash
# Data-retention scheduling.
#   ./scripts/ops/retention-cron.sh run [--dry-run]       run the retention job once now (inside the backend container)
#   sudo ./scripts/ops/retention-cron.sh install [--user campusface] [--no-backup]
#                                                         install /etc/cron.d/campusface (retention + nightly backup)
#   sudo ./scripts/ops/retention-cron.sh uninstall
# Retention windows come from .env (RETENTION_*_DAYS; 0 = keep forever) and the job writes an
# audit_logs entry (action retention.run). Cron uses the SERVER timezone: bootstrap-vps.sh sets UTC.
set -euo pipefail
# shellcheck source=scripts/ops/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

CRON_FILE=/etc/cron.d/campusface
cmd="${1:-}"; shift || true

case "$cmd" in
  run)
    need docker
    dry=()
    [ "${1:-}" = "--dry-run" ] && dry=(--dry-run)
    compose exec -T backend python -m app.cli run-retention "${dry[@]}"
    ;;
  install)
    [ "$(id -u)" -eq 0 ] || die "run with sudo"
    require_env_file
    USER_NAME=campusface; BACKUP=1
    while [ $# -gt 0 ]; do
      case "$1" in
        --user) USER_NAME="$2"; shift 2 ;;
        --no-backup) BACKUP=0; shift ;;
        *) die "unknown option $1" ;;
      esac
    done
    id "$USER_NAME" >/dev/null 2>&1 || die "user $USER_NAME does not exist (run bootstrap-vps.sh)"
    HOUR="$(env_get RETENTION_RUN_HOUR_UTC 3)"
    mkdir -p /var/log/campusface
    chown "$USER_NAME" /var/log/campusface
    {
      echo "# Managed by scripts/ops/retention-cron.sh. Server time must be UTC (timedatectl)."
      echo "SHELL=/bin/bash"
      echo "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
      echo "0 $HOUR * * * $USER_NAME cd $REPO_ROOT && ./scripts/ops/retention-cron.sh run >> /var/log/campusface/retention.log 2>&1"
      if [ "$BACKUP" -eq 1 ]; then
        echo "30 $(( (HOUR + 23) % 24 )) * * * $USER_NAME cd $REPO_ROOT && ./scripts/ops/backup.sh >> /var/log/campusface/backup.log 2>&1"
      fi
    } > "$CRON_FILE"
    chmod 644 "$CRON_FILE"
    log "installed $CRON_FILE:"; cat "$CRON_FILE"
    ;;
  uninstall)
    [ "$(id -u)" -eq 0 ] || die "run with sudo"
    rm -f "$CRON_FILE"
    log "removed $CRON_FILE"
    ;;
  *)
    sed -n '2,9p' "$0"; exit 2 ;;
esac
