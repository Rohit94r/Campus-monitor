#!/usr/bin/env bash
# Create the CompreFace admin user, application and Face Recognition service through CompreFace's
# admin REST API (through the loopback-only UI port, which proxies /admin) and print the API key.
#   ./scripts/ops/compreface-key.sh [--write-env]
#     --write-env   store the key in .env (COMPREFACE_RECOGNITION_API_KEY) and print the next step
# Credentials: COMPREFACE_ADMIN_EMAIL (default admin@campusface.local) and COMPREFACE_ADMIN_PASSWORD
# (default: generated and printed once; store it in your password manager).
#
# STATUS: written against CompreFace 1.2.0's documented admin API (register -> oauth/token -> app ->
# model). It could NOT be executed in the arm64 dev environment (CompreFace has no arm64 images), so it is
# UNVERIFIED end to end. If any step fails, the script prints the HTTP body; fall back to the UI steps in
# docs/deployment-vps.md section 8 (they produce the identical key).
set -euo pipefail
# shellcheck source=scripts/ops/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need curl; need python3
require_env_file

PORT="$(env_get COMPREFACE_UI_PORT 8001)"
BASE="http://127.0.0.1:${PORT}"
EMAIL="${COMPREFACE_ADMIN_EMAIL:-admin@campusface.local}"
PASS="${COMPREFACE_ADMIN_PASSWORD:-}"
if [ -z "$PASS" ]; then PASS="$(openssl rand -base64 18 | tr -d '/+=' | cut -c1-20)Aa1"; GENERATED=1; fi

jget() { python3 -c "import sys,json; d=json.load(sys.stdin); print(d$1)"; }
call() { # method path [json] [token]
  local m="$1" path="$2" body="${3:-}" tok="${4:-}" out code
  out="$(mktemp)"
  code="$(curl -sS -o "$out" -w '%{http_code}' -X "$m" "$BASE$path" -H 'Content-Type: application/json' \
          ${tok:+-H "Authorization: Bearer $tok"} ${body:+-d "$body"})" || die "cannot reach $BASE (is the compreface profile up?)"
  if [ "$code" -ge 400 ]; then echo "HTTP $code on $m $path: $(cat "$out")" >&2; rm -f "$out"; return 1; fi
  cat "$out"; rm -f "$out"
}

log "waiting for CompreFace admin at $BASE"
for _ in $(seq 1 60); do curl -sf -o /dev/null "$BASE/" && break; sleep 5; done

# 1. register (ignore "already exists": then COMPREFACE_ADMIN_PASSWORD must be the existing one)
call POST /admin/user/register "{\"firstName\":\"Campus\",\"lastName\":\"Admin\",\"email\":\"$EMAIL\",\"password\":\"$PASS\"}" >/dev/null 2>&1 \
  || warn "register failed or user exists; continuing with login"

# 2. token (OAuth password grant; the client id/secret pair is fixed by CompreFace)
BASIC="$(printf 'CommonClientId:password' | base64)"
tok_resp="$(curl -sS -X POST "$BASE/admin/oauth/token?grant_type=password&username=$EMAIL&password=$PASS" \
            -H "Authorization: Basic $BASIC")"
TOKEN="$(printf '%s' "$tok_resp" | jget "['access_token']" 2>/dev/null)" || die "login failed: $tok_resp"

# 3. application + recognition service
app="$(call POST /admin/app '{"name":"campusface"}' "$TOKEN")" || die "create app failed"
APP_ID="$(printf '%s' "$app" | jget "['id']")"
model="$(call POST "/admin/app/$APP_ID/model" '{"name":"recognition","type":"RECOGNITION"}' "$TOKEN")" || die "create service failed"
KEY="$(printf '%s' "$model" | jget "['apiKey']")"
[ -n "$KEY" ] || die "no apiKey in response: $model"

echo "COMPREFACE_RECOGNITION_API_KEY=$KEY"
[ -n "${GENERATED:-}" ] && echo "CompreFace admin login: $EMAIL / $PASS  (shown once)"
if [ "${1:-}" = "--write-env" ]; then
  sed -i.bak -E "s|^COMPREFACE_RECOGNITION_API_KEY=.*|COMPREFACE_RECOGNITION_API_KEY=$KEY|" "$REPO_ROOT/.env" && rm -f "$REPO_ROOT/.env.bak"
  log "key written to .env. Next: set RECOGNITION_ENGINE=compreface, then ./scripts/ops/deploy.sh --no-build --skip-backup, then Reindex"
fi
