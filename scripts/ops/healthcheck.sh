#!/usr/bin/env bash
# Smoke-check a running deployment. Exit 0 = all good, 1 = something failed.
#   ./scripts/ops/healthcheck.sh [BASE_URL]        default: https://$DOMAIN (prod) or http://localhost:$GATEWAY_HTTP_PORT (dev)
# Checks: container states, public /health (backend + engine + storage), frontend, blocked internal paths.
set -uo pipefail
# shellcheck source=scripts/ops/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need curl
require_env_file

if [ "${COMPOSE_MODE:-prod}" = "prod" ]; then
  BASE="${1:-https://$(env_get DOMAIN)}"
else
  BASE="${1:-http://localhost:$(env_get GATEWAY_HTTP_PORT 8080)}"
fi
CURL=(curl -sS --max-time 15)
[ "${INSECURE:-0}" = "1" ] && CURL+=(-k)   # e.g. DOMAIN=localhost uses Caddy's internal CA

fail=0
check() { # name, ok(0/1), detail
  if [ "$2" -eq 0 ]; then printf '  ok    %s\n' "$1"; else printf '  FAIL  %s  %s\n' "$1" "${3:-}"; fail=1; fi
}

echo "containers:"
if bad="$(compose ps --format '{{.Service}} {{.Status}}' 2>/dev/null | grep -E 'unhealthy|Restarting|Exited \([1-9]' )" && [ -n "$bad" ]; then
  check "all containers healthy/running" 1 "$(echo "$bad" | tr '\n' ';')"
else
  check "all containers healthy/running" 0
fi

echo "endpoints ($BASE):"
body="$("${CURL[@]}" "$BASE/health" 2>&1)"; rc=$?
check "GET /health reachable" $rc "$body"
if [ $rc -eq 0 ]; then
  echo "    $body" | cut -c1-300
  if grep -q '"status"[[:space:]]*:[[:space:]]*"ok"' <<<"$body"; then
    check "backend reports status=ok" 0
  else
    # degraded = db up but engine/redis/storage not ready (e.g. CompreFace API key not set yet)
    printf '  WARN  backend status is not "ok" (degraded): see the checks above\n'
  fi
fi
code="$("${CURL[@]}" -o /dev/null -w '%{http_code}' "$BASE/" 2>/dev/null)"
check "frontend / reachable: 200 or login redirect (got $code)" "$({ [ "$code" = 200 ] || [ "$code" = 307 ] || [ "$code" = 302 ]; } && echo 0 || echo 1)"
code="$("${CURL[@]}" -o /dev/null -w '%{http_code}' "$BASE/api/v1/persons" 2>/dev/null)"
check "API requires auth (got $code)" "$([ "$code" = 401 ] || [ "$code" = 403 ] && echo 0 || echo 1)"
for p in /metrics /api/v1/internal/cameras; do
  code="$("${CURL[@]}" -o /dev/null -w '%{http_code}' "$BASE$p" 2>/dev/null)"
  check "$p not public (got $code)" "$([ "$code" = 404 ] && echo 0 || echo 1)"
done

# Retention must have run recently (daily sidecar `retention`; first run happens at RETENTION_RUN_HOUR_UTC).
if compose ps --services 2>/dev/null | grep -qx postgres; then
  n="$(compose exec -T postgres psql -U "$(env_get POSTGRES_USER campusface)" -d "$(env_get POSTGRES_DB campusface)" -Atc \
      "select count(*) from audit_logs where action='retention.run' and ts > now() - interval '48 hours'" 2>/dev/null | tr -d '[:space:]')"
  if [ "${n:-0}" = "0" ]; then
    printf '  WARN  no retention.run audit entry in the last 48h (retention sidecar not running, or the deployment is <1 day old)\n'
  else
    check "retention ran in the last 48h ($n run(s))" 0
  fi
fi

[ $fail -eq 0 ] && echo "HEALTHY" || echo "UNHEALTHY"
exit $fail
