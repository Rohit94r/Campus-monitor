#!/bin/sh
# Runs DB migrations once (set RUN_MIGRATIONS=false to skip), then execs the command.
set -e
if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  echo '{"event":"alembic_upgrade_start","service":"backend"}'
  alembic upgrade head
fi
exec "$@"
