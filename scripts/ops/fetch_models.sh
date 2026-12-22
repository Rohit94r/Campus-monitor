#!/usr/bin/env bash
# Download the OpenCV Zoo face models used by the opencv_sface engine and by the worker's detector
# into ./models (git-ignored), verifying SHA-256. Idempotent; re-downloads on checksum mismatch.
#   ./scripts/ops/fetch_models.sh
# Sources (Git LFS, so use github.com/.../raw/, not raw.githubusercontent.com):
#   YuNet 2023mar  (MIT)         face detection
#   SFace 2021dec  (Apache-2.0)  face embeddings (128-d)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DEST="${MODELS_DIR_HOST:-$ROOT/models}"
mkdir -p "$DEST"

BASE="https://github.com/opencv/opencv_zoo/raw/main/models"
FILES=(
  "face_detection_yunet_2023mar.onnx|$BASE/face_detection_yunet/face_detection_yunet_2023mar.onnx|8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
  "face_recognition_sface_2021dec.onnx|$BASE/face_recognition_sface/face_recognition_sface_2021dec.onnx|0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"
)

sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

for entry in "${FILES[@]}"; do
  IFS='|' read -r name url want <<<"$entry"
  target="$DEST/$name"
  if [ -f "$target" ] && [ "$(sha256 "$target")" = "$want" ]; then
    echo "ok    $name (checksum verified)"
    continue
  fi
  echo "fetch $name"
  tmp="$(mktemp "$DEST/.dl.XXXXXX")"
  curl -fL --retry 3 --connect-timeout 20 -o "$tmp" "$url"
  got="$(sha256 "$tmp")"
  if [ "$got" != "$want" ]; then
    echo "ERROR: checksum mismatch for $name (expected $want, got $got)" >&2
    exit 1
  fi
  mv "$tmp" "$target"
  chmod 644 "$target"
  echo "ok    $name"
done
echo "models ready in $DEST"
