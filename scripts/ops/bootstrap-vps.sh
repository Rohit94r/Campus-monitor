#!/usr/bin/env bash
# One-time preparation of a fresh Ubuntu 22.04/24.04 VPS (run as root or with sudo):
#   sudo ./scripts/ops/bootstrap-vps.sh [--user campusface] [--swap-gb 4] [--no-fail2ban]
# Installs Docker Engine + compose plugin from Docker's apt repo, configures ufw (22/80/443 only),
# optional fail2ban for sshd, a swap file, unattended security upgrades and a service user.
# Idempotent: safe to re-run. It never touches SSH daemon settings (to avoid locking you out);
# harden SSH (key-only login) yourself as described in docs/deployment-vps.md.
set -euo pipefail

SVC_USER="campusface"
SWAP_GB=4
FAIL2BAN=1
while [ $# -gt 0 ]; do
  case "$1" in
    --user) SVC_USER="$2"; shift 2 ;;
    --swap-gb) SWAP_GB="$2"; shift 2 ;;
    --no-fail2ban) FAIL2BAN=0; shift ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
. /etc/os-release
[ "${ID:-}" = "ubuntu" ] || { echo "this script targets Ubuntu (found ${ID:-unknown})" >&2; exit 1; }
log() { printf '[bootstrap] %s\n' "$*"; }

log "apt update + base packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y --no-install-recommends ca-certificates curl gnupg ufw cron gpg git openssl unattended-upgrades

if ! command -v docker >/dev/null 2>&1; then
  log "installing Docker Engine from download.docker.com"
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
else
  log "docker already installed: $(docker --version)"
fi
systemctl enable --now docker
timedatectl set-timezone UTC || true   # retention/backup cron assume server time is UTC

# Rotate container logs host-wide as a second line of defence (compose also sets per-service limits).
if [ ! -f /etc/docker/daemon.json ]; then
  cat > /etc/docker/daemon.json <<'JSON'
{ "log-driver": "json-file", "log-opts": { "max-size": "10m", "max-file": "5" } }
JSON
  systemctl restart docker
fi

log "service user '$SVC_USER' (docker group)"
id "$SVC_USER" >/dev/null 2>&1 || adduser --disabled-password --gecos "CampusFace service" "$SVC_USER"
usermod -aG docker "$SVC_USER"

log "firewall: allow 22, 80, 443 only"
ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw allow 443/udp
ufw --force enable
# NOTE: docker publishes ports by editing iptables directly and can bypass ufw. That is why
# docker-compose.prod.yml publishes ONLY 80/443 (+ CompreFace UI and RTSP on 127.0.0.1).

if [ "$FAIL2BAN" -eq 1 ]; then
  log "fail2ban (sshd jail)"
  apt-get install -y fail2ban
  cat > /etc/fail2ban/jail.d/sshd-campusface.local <<'JAIL'
[sshd]
enabled = true
maxretry = 5
findtime = 10m
bantime = 1h
JAIL
  systemctl enable --now fail2ban
  systemctl restart fail2ban
fi

if [ -z "$(swapon --show)" ]; then
  log "creating ${SWAP_GB}G swap file (/swapfile)"
  fallocate -l "${SWAP_GB}G" /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=$((SWAP_GB * 1024))
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  echo 'vm.swappiness=10' > /etc/sysctl.d/99-campusface.conf
  sysctl -p /etc/sysctl.d/99-campusface.conf >/dev/null
else
  log "swap already present, skipping"
fi

log "unattended security upgrades enabled"
dpkg-reconfigure -f noninteractive unattended-upgrades || true

mkdir -p /var/backups/campusface
chown "$SVC_USER":"$SVC_USER" /var/backups/campusface
chmod 700 /var/backups/campusface

log "done. Next: log in as '$SVC_USER' (copy your SSH key to ~$SVC_USER/.ssh/authorized_keys), clone the repo, run make env, edit .env, ./scripts/ops/deploy.sh"
docker --version
docker compose version
