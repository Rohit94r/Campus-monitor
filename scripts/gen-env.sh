#!/bin/sh
# Create .env from .env.example with generated secrets. No-op if .env already exists.
# (Bootstrap-owned helper behind `make env`.)
set -e
cd "$(dirname "$0")/.."
if [ -f .env ]; then
  echo ".env already exists"
  exit 0
fi
cp .env.example .env
for k in POSTGRES_PASSWORD REDIS_PASSWORD MINIO_SECRET_KEY SERVICE_TOKEN METRICS_TOKEN COMPREFACE_POSTGRES_PASSWORD; do
  v=$(openssl rand -hex 24)
  perl -pi -e "s|^$k=CHANGE_ME\w*|$k=$v|" .env
done
v=$(openssl rand -hex 32)
perl -pi -e "s|^JWT_SECRET=CHANGE_ME_JWT|JWT_SECRET=$v|" .env
pw=$(openssl rand -hex 8)
perl -pi -e "s|^ADMIN_BOOTSTRAP_PASSWORD=CHANGE_ME_ADMIN|ADMIN_BOOTSTRAP_PASSWORD=$pw|" .env
echo "Created .env. Admin login: admin / $pw  (you must change it at first login)"
