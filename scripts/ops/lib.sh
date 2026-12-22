#!/usr/bin/env bash
# Shared helpers for scripts/ops/*.sh (sourced, not executed).
# shellcheck shell=bash

OPS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$OPS_DIR/../.." && pwd)"
cd "$REPO_ROOT" || exit 1

log()  { printf '[%s] %s\n' "$(date -u +%FT%TZ)" "$*"; }
warn() { printf '[%s] WARN: %s\n' "$(date -u +%FT%TZ)" "$*" >&2; }
die()  { printf '[%s] ERROR: %s\n' "$(date -u +%FT%TZ)" "$*" >&2; exit 1; }

need() { command -v "$1" >/dev/null 2>&1 || die "missing required command: $1"; }

# Read one KEY from .env without sourcing it (values may contain spaces or '#').
env_get() {
  local key="$1" default="${2:-}" line
  line="$(grep -E "^${key}=" "$REPO_ROOT/.env" 2>/dev/null | tail -n1 || true)"
  if [ -z "$line" ]; then printf '%s' "$default"; return; fi
  line="${line#*=}"
  line="$(sed -E 's/[[:space:]]+#.*$//; s/[[:space:]]+$//' <<<"$line")"   # drop inline comment (same as compose)
  # strip surrounding quotes
  line="${line%\"}"; line="${line#\"}"; line="${line%\'}"; line="${line#\'}"
  printf '%s' "${line:-$default}"
}

# COMPOSE_MODE=prod (default on the VPS) or dev. Extra compose args come from COMPOSE_PROFILES in .env.
compose() {
  local files=(-f docker-compose.yml)
  if [ "${COMPOSE_MODE:-prod}" = "prod" ]; then files+=(-f docker-compose.prod.yml); fi
  docker compose "${files[@]}" "$@"
}

require_env_file() {
  [ -f "$REPO_ROOT/.env" ] || die ".env not found. Run: make env   (or see docs/deployment-vps.md step 5)"
}
