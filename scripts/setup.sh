#!/usr/bin/env bash
# One-command setup for a fresh machine (Ubuntu/Debian, macOS, WSL2).
# Usage: scripts/setup.sh [--check-only] [--dev] [--compreface] [--no-start] [--install-docker] [--help]
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

CHECK_ONLY=0; DEV=0; COMPREFACE=0; NO_START=0; INSTALL_DOCKER=0
MIN_DISK_GB=15; MIN_RAM_GB=8; HEALTH_TIMEOUT=300
BASE_URL="${BASE_URL:-http://localhost:8080}"

usage() {
  cat <<USAGE
CampusFace setup for a fresh machine.

Usage: scripts/setup.sh [options]
  --check-only       run all prerequisite checks, change nothing
  --dev              start with 'make up-dev' (adds mediamtx + mock streamer for webcam/RTSP tests)
  --compreface       start with 'make up-compreface' (x86_64 only; heavy, optional)
  --no-start         prepare .env and models but do not start containers
  --install-docker   Ubuntu/Debian only: install Docker via get.docker.com (uses sudo, asks first)
  -h, --help         this help

Default: opencv_sface engine via 'make up'. Safe to re-run (idempotent).
Docs: docs/setup-new-machine.md, scripts/setup-windows.md
USAGE
}

for a in "$@"; do
  case "$a" in
    --check-only) CHECK_ONLY=1 ;;
    --dev) DEV=1 ;;
    --compreface) COMPREFACE=1 ;;
    --no-start) NO_START=1 ;;
    --install-docker) INSTALL_DOCKER=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $a" >&2; usage >&2; exit 2 ;;
  esac
done

ok()   { printf '  [ok]   %s\n' "$*"; }
warn() { printf '  [warn] %s\n' "$*"; }
bad()  { printf '  [FAIL] %s\n' "$*"; FAILED=1; }
FAILED=0

# ---------------------------------------------------------------- OS / arch
UNAME_S="$(uname -s)"; ARCH="$(uname -m)"; OS=unknown; PKG=""
if [ "$UNAME_S" = Darwin ]; then OS=macos
elif [ "$UNAME_S" = Linux ]; then
  if grep -qi microsoft /proc/version 2>/dev/null; then OS=wsl2; else OS=linux; fi
  # shellcheck disable=SC1091
  if [ -r /etc/os-release ]; then . /etc/os-release; PKG="${ID:-}"; fi
fi
case "$ARCH" in x86_64|amd64) ARCH=x86_64 ;; arm64|aarch64) ARCH=arm64 ;; esac

echo "== System"
echo "  OS: $OS ${PKG:+($PKG) }arch: $ARCH"
if [ "$OS" = unknown ]; then bad "unsupported OS (use Ubuntu/Debian, macOS or WSL2; see scripts/setup-windows.md)"; fi
if [ "$OS" = linux ] && [ "$PKG" != ubuntu ] && [ "$PKG" != debian ]; then warn "untested distro '$PKG'; Ubuntu/Debian is the supported Linux"; fi

install_hint() { # $1 = tool
  case "$OS:$1" in
    macos:git)    echo "xcode-select --install   (or: brew install git)" ;;
    macos:docker) echo "brew install --cask docker   then open Docker Desktop once (or Colima: brew install colima docker docker-compose && colima start --cpu 4 --memory 8)" ;;
    linux:git|wsl2:git) echo "sudo apt-get update && sudo apt-get install -y git curl" ;;
    linux:docker) echo "scripts/setup.sh --install-docker   (or: curl -fsSL https://get.docker.com | sudo sh && sudo usermod -aG docker \$USER, then re-login)" ;;
    wsl2:docker)  echo "Install Docker Desktop for Windows, enable Settings > Resources > WSL integration for this distro (see scripts/setup-windows.md)" ;;
    *) echo "see docs/setup-new-machine.md" ;;
  esac
}

# ---------------------------------------------------------------- tools
echo "== Tools"
for t in git curl make; do
  if command -v "$t" >/dev/null 2>&1; then ok "$t"; else bad "$t missing. Install: $(install_hint git)"; fi
done

do_install_docker() {
  if [ "$OS" != linux ] || { [ "$PKG" != ubuntu ] && [ "$PKG" != debian ]; }; then
    echo "--install-docker only supports Ubuntu/Debian Linux." >&2; return 1; fi
  echo "About to run the official installer: curl -fsSL https://get.docker.com | sudo sh (needs sudo)."
  printf 'Proceed? [y/N] '; read -r ans
  [ "$ans" = y ] || [ "$ans" = Y ] || { echo "Skipped."; return 1; }
  curl -fsSL https://get.docker.com -o /tmp/get-docker.sh
  sudo sh /tmp/get-docker.sh
  sudo usermod -aG docker "$USER"
  echo "Docker installed. Log out/in (or run 'newgrp docker') so group membership applies, then re-run this script."
}

DOCKER_OK=0
if command -v docker >/dev/null 2>&1; then
  ok "docker $(docker --version 2>/dev/null | cut -d' ' -f3 | tr -d ,)"
  if docker compose version >/dev/null 2>&1; then
    ok "docker compose v2 ($(docker compose version --short 2>/dev/null))"
    if docker info >/dev/null 2>&1; then ok "docker daemon reachable"; DOCKER_OK=1
    else bad "docker daemon not reachable (start Docker Desktop/Colima, or on Linux: sudo systemctl start docker; add yourself to the docker group)"; fi
  else
    bad "docker compose v2 plugin missing. Install: $( [ "$OS" = linux ] && echo 'sudo apt-get install -y docker-compose-plugin' || install_hint docker )"
  fi
else
  bad "docker missing. Install: $(install_hint docker)"
  if [ "$INSTALL_DOCKER" = 1 ] && [ "$CHECK_ONLY" = 0 ]; then
    do_install_docker || true; exit 1
  fi
fi

# ---------------------------------------------------------------- resources
echo "== Resources"
if [ "$OS" = macos ]; then FREE_KB=$(df -k . | awk 'NR==2{print $4}'); RAM_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
else FREE_KB=$(df -Pk . | awk 'NR==2{print $4}'); RAM_GB=$(( $(awk '/MemTotal/{print $2}' /proc/meminfo 2>/dev/null || echo 0) / 1048576 )); fi
FREE_GB=$(( FREE_KB / 1048576 ))
if [ "$FREE_GB" -ge "$MIN_DISK_GB" ]; then ok "free disk ${FREE_GB} GB (>= ${MIN_DISK_GB})"; else bad "free disk ${FREE_GB} GB < ${MIN_DISK_GB} GB needed for images + volumes"; fi
if [ "$RAM_GB" -ge "$MIN_RAM_GB" ]; then ok "RAM ${RAM_GB} GB"; else warn "RAM ${RAM_GB} GB < ${MIN_RAM_GB} GB recommended (CompreFace needs more; give Docker >= 6 GB)"; fi

# ---------------------------------------------------------------- GPU
echo "== GPU"
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
  ok "NVIDIA GPU: $(nvidia-smi -L | head -1)"
  if [ "$DOCKER_OK" = 1 ] && grep -qi nvidia <<<"$(docker info 2>/dev/null)"; then ok "NVIDIA container toolkit runtime present"
  else warn "NVIDIA container toolkit not detected in docker"; fi
  warn "GPU detected, but this repo ships no GPU compose services: running in CPU mode (see docs/known-limitations.md)"
else
  echo "  No NVIDIA GPU detected: CPU mode (this is the supported default)."
fi

# ---------------------------------------------------------------- engine recommendation
echo "== Engine"
if [ "$ARCH" = x86_64 ]; then
  echo "  x86_64: default opencv_sface; CompreFace optional via --compreface (>= 8 GB RAM)."
else
  echo "  $ARCH: use opencv_sface (default). CompreFace images are amd64-only and run emulated/slow here."
  if [ "$COMPREFACE" = 1 ]; then warn "--compreface on $ARCH is not recommended (emulation); continuing as requested"; fi
fi

# ---------------------------------------------------------------- network
LAN_IP=""
if [ "$OS" = macos ]; then LAN_IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || true)
else LAN_IP=$(hostname -I 2>/dev/null | awk '{print $1}' || true); fi
[ "$OS" = wsl2 ] && warn "WSL2: LAN IP shown may be the WSL virtual IP; use the Windows Wi-Fi IPv4 (ipconfig) for phone URLs"

if [ "$CHECK_ONLY" = 1 ]; then
  echo
  if [ "$FAILED" = 0 ]; then echo "Check-only: all prerequisites OK. Run scripts/setup.sh to continue."; else echo "Check-only: fix the [FAIL] items above, then re-run."; fi
  exit "$FAILED"
fi
[ "$FAILED" = 0 ] || { echo; echo "Fix the [FAIL] items above and re-run." >&2; exit 1; }

# ---------------------------------------------------------------- setup
echo "== Setup"
make env
make models
if [ "$NO_START" = 1 ]; then echo "--no-start: skipping container start. Run: make up"; exit 0; fi
if [ "$COMPREFACE" = 1 ]; then make up-compreface
elif [ "$DEV" = 1 ]; then make up-dev
else make up; fi

echo "== Waiting for health ($BASE_URL/health, up to ${HEALTH_TIMEOUT}s)"
t=0
until curl -fsS "$BASE_URL/health" >/dev/null 2>&1; do
  t=$((t+5)); [ "$t" -le "$HEALTH_TIMEOUT" ] || { echo "Timed out. Check: make ps ; make logs SERVICE=backend" >&2; exit 1; }
  sleep 5
done
ok "healthy"

ADMIN_USER=$(grep -E '^ADMIN_BOOTSTRAP_USERNAME=' .env | head -1 | cut -d= -f2- | sed 's/[[:space:]]*#.*//')
echo
echo "== Ready"
echo "  Admin username: ${ADMIN_USER:-admin}"
echo "  Admin password: stored in .env (read it with: grep ADMIN_BOOTSTRAP_PASSWORD .env). You must change it at first login."
echo "  On this machine: $BASE_URL/login"
if [ -n "$LAN_IP" ]; then
  echo "  From your phone (same Wi-Fi):"
  echo "    http://$LAN_IP:8080/login"
  echo "    http://$LAN_IP:8080/capture"
  echo "  Note: phone cameras need HTTPS except on localhost; see docs/setup-new-machine.md if /capture cannot open the camera."
fi
cat <<NEXT

Next steps:
  1. Log in as admin, create a student (yourself) and enroll with consent.
  2. Add an RTSP camera (Cameras page), or use your laptop webcam as RTSP:
     make up-dev   # starts mediamtx; then publish with ffmpeg (see docs/setup-new-machine.md)
  3. make demo for an automated end-to-end run; make ps / make logs for status.
NEXT
