#!/usr/bin/env bash
# End-to-end demo against a RUNNING stack (make up / docker compose up -d).
# Prepares LFW stand-in test data (first run downloads ~232 MB), seeds demo users/cameras,
# enrolls people, recognizes probes via the mobile endpoint, waits for the worker to process the
# mock videos, prints a timeline. Exits non-zero if acceptance checks fail.
#
# Env: BASE_URL (default http://localhost:8080), DEMO_CAMERA_MODE=file|rtsp, WAIT_WORKER_SECONDS,
#      HEALTH_TIMEOUT, DEMO_* thresholds (see run_demo.py). Flag: --skip-rtsp
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PY="${PYTHON:-$ROOT/apps/backend/.venv/bin/python}"
export BASE_URL="${BASE_URL:-http://localhost:8080}"
export ALLOW_DEMO_SEED=true

if [ ! -x "$PY" ]; then
  echo "Backend venv missing: run 'cd apps/backend && uv venv --python 3.12 .venv && uv pip install -e .[dev]'" >&2
  exit 2
fi
command -v ffmpeg >/dev/null || { echo "ffmpeg is required to build mock videos" >&2; exit 2; }

if [ ! -f "$ROOT/data/demo/manifest.json" ]; then
  echo "[demo] building test data (public LFW benchmark, LOCAL TESTING ONLY)"
  "$PY" "$ROOT/scripts/demo/prepare_data.py"
fi
mkdir -p "$ROOT/data/mock-videos"
cp -n "$ROOT"/data/demo/videos/*.mp4 "$ROOT/data/mock-videos/" 2>/dev/null || true

echo "[demo] target: $BASE_URL"
echo "[demo] NOTE: mock videos are read by the worker from /data/mock-videos (file:// cameras)."
exec "$PY" "$ROOT/scripts/demo/run_demo.py" "$@"
