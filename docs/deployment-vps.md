# VPS deployment runbook (Ubuntu, Docker Compose, Caddy HTTPS)

Target: one Ubuntu 22.04/24.04 x86_64 VPS, 4 vCPU / 8 GB RAM, 60+ GB disk, public IPv4, a DNS name you control.
Everything runs in Docker Compose; only Caddy listens on the public interface (80/443).

> This data is biometric and personal. Deploy only for an authorized, consented college program, keep
> the VPS and backups encrypted/private, and read `docs/risk-and-privacy.md` before going live.

```
Internet --443--> Caddy (gateway) --> frontend (Next.js)         /
                                  \-> backend (FastAPI)           /api/v1/*, /health
          never routed: /metrics, /api/v1/internal/*, MinIO, CompreFace UI, Postgres, Redis
worker (RTSP) -> backend over the internal docker network (service token)
```

## 0. Files this runbook uses

| File | Purpose |
|---|---|
| `docker-compose.yml` | base stack (dev defaults; profiles `compreface`, `dev`) |
| `docker-compose.prod.yml` | prod overrides: only 80/443 published, `ENV=production`, secure cookies, CORS = your domain |
| `infra/Caddyfile` | HTTPS reverse proxy, security headers, body limits, blocks internal paths |
| `scripts/ops/bootstrap-vps.sh` | one-time server prep (Docker, firewall, swap, fail2ban, user) |
| `scripts/ops/deploy.sh` | preflight, backup, build, up, wait healthy, smoke test |
| `scripts/ops/backup.sh` / `restore.sh` | Postgres + CompreFace DB + MinIO backup / restore with rotation |
| `scripts/ops/retention-cron.sh` | run retention now, or install cron (retention + nightly backup) |
| `scripts/ops/healthcheck.sh` | post-deploy smoke checks |
| `scripts/ops/fetch_models.sh` | downloads the SHA-256-verified YuNet/SFace ONNX models into `./models` |

## 1. DNS

Create an `A` record (and `AAAA` if the VPS has IPv6) for e.g. `campus.example.edu` pointing at the VPS IP.
Wait until `dig +short campus.example.edu` returns it. Caddy obtains a Let's Encrypt certificate on first
start, which needs ports 80 and 443 reachable from the internet. Let's Encrypt cannot issue certificates for a bare IP, so you need a DNS name (a subdomain of a college
domain is ideal). Without one, terminate TLS on a college-managed load balancer and use `DOMAIN=:80` behind it.

## 2. Prepare the server (once)

As a sudo-capable user on the fresh VPS:

```bash
sudo apt-get update && sudo apt-get install -y git
git clone <your repo url> campusface && cd campusface
sudo ./scripts/ops/bootstrap-vps.sh --user campusface --swap-gb 4
```

This installs Docker Engine + compose plugin, allows only 22/80/443 in `ufw`, enables fail2ban for sshd,
creates a swap file (the CompreFace JVMs can spike), sets the server clock to UTC (cron assumes UTC),
enables unattended security upgrades, and creates the `campusface` user (docker group, `/var/backups/campusface`).

Then, from your workstation, copy your SSH key to that user and log in as it:
`ssh-copy-id campusface@<vps>`. Afterwards harden SSH yourself (the script deliberately does not touch
`sshd_config` so it cannot lock you out): `PasswordAuthentication no`, `PermitRootLogin no`, then
`sudo systemctl reload ssh` (as your sudo-capable admin user).
The `campusface` user has docker access but NO sudo by design: do every `sudo` step (bootstrap, cron install,
sshd reload) as the admin user you used in step 2, and day-to-day `deploy.sh`/`backup.sh` as `campusface`. Move/clone the repo to the service user's home (`/home/campusface/campusface`).

Docker note: published container ports bypass `ufw`. That is why the prod compose file publishes nothing but
Caddy's 80/443 (CompreFace UI and dev RTSP bind to `127.0.0.1` only).

## 3. Get the code and models

```bash
cd ~/campusface
./scripts/ops/fetch_models.sh        # ~37 MB, checksum verified, needed by opencv_sface + worker detector
```

## 4. Generate secrets and configure `.env`

```bash
./scripts/gen-env.sh                 # creates .env with random hex secrets; prints the bootstrap admin password
chmod 600 .env
```

It replaces every `CHANGE_ME_*` with `openssl rand -hex` values. If you prefer to do it by hand:
`openssl rand -hex 32` for `JWT_SECRET`, `openssl rand -hex 24` for the DB/Redis/MinIO/service secrets
(use hex only so the values are URL-safe in connection strings).

Edit `.env` and set at least:

```bash
ENV=production
DOMAIN=campus.example.edu
COOKIE_SECURE=true
CORS_ORIGINS=https://campus.example.edu
EXPO_PUBLIC_API_BASE_URL=https://campus.example.edu
NEXT_PUBLIC_COLLEGE_NAME="Your College"
COLLEGE_NAME="Your College"
ADMIN_BOOTSTRAP_USERNAME=admin      # password was generated above; you must change it at first login
RECOGNITION_ENGINE=opencv_sface     # switch to compreface after step 8
BACKUP_ENCRYPT_PASSPHRASE=<long random passphrase>   # openssl rand -base64 32 ; store it in a password manager!
```

The backend refuses to start in production with any `CHANGE_ME` secret, a short `JWT_SECRET`, `*` in
`CORS_ORIGINS` or `COOKIE_SECURE=false`. `docker-compose.prod.yml` also forces `ENV=production`,
`COOKIE_SECURE=true` and `CORS_ORIGINS=https://$DOMAIN` for the containers.

Never commit `.env`; it is git-ignored. Rotating secrets: edit `.env`, `./scripts/ops/deploy.sh --no-build --skip-backup`.
Rotating `POSTGRES_PASSWORD`/`MINIO_SECRET_KEY` after first start also requires changing them inside those
services (`ALTER USER`, `mc admin user`), because the volumes keep the old value.

## 5. Optional: enrollment photos and the college name

Enrollment folders are mounted read-only at `/enrollment` in the backend:

```
data/enrollment/students/<student_id>_<Full_Name>/*.jpg
data/enrollment/teachers/<teacher_id>_<Full_Name>/*.jpg
```

Copy them with `rsync -av --chmod=D700,F600 ./enrollment/ campusface@vps:~/campusface/data/enrollment/`
(over SSH only). Import later via the dashboard (Enrollment -> bulk import) or
`docker compose exec backend python scripts/bulk_enroll.py` (see README).

## 6. Deploy

```bash
./scripts/ops/deploy.sh --skip-backup      # first deploy: nothing to back up yet
```

What happens: preflight checks `.env` -> `docker compose build` -> `up -d` -> the one-shot `migrate`
(Alembic) and `minio-init` (private bucket) run first -> backend/frontend/worker/rq-worker/gateway start
when their dependencies are healthy -> the script waits for every container to be healthy and runs
`healthcheck.sh`. Caddy fetches the TLS certificate on the first HTTPS request (watch
`docker compose logs -f gateway`).

Verify manually:

```bash
curl -fsS https://campus.example.edu/health          # {"status":"ok",...}
curl -s -o /dev/null -w '%{http_code}\n' https://campus.example.edu/metrics            # 404 (not public)
curl -s -o /dev/null -w '%{http_code}\n' https://campus.example.edu/api/v1/persons     # 401 (auth required)
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
```

Tip: `export COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml` in your shell (or `~/.bashrc`) so plain
`docker compose ...` commands use the prod files.

## 7. First admin login

Open `https://campus.example.edu`, log in as `admin` with the generated `ADMIN_BOOTSTRAP_PASSWORD` (the
first admin is created only when the users table is empty). You are forced to change the password. Then:

1. Users -> create named `operator` and `viewer` accounts (role-based access: admin / operator / viewer).
2. Keep `ADMIN_BOOTSTRAP_PASSWORD` set in `.env` (do NOT delete it): with `ENV=production` the backend refuses to boot
   if it is empty or a `CHANGE_ME` placeholder (`validate_production`). It is only used to create the first admin on an
   empty database, so after rotation it is inert; the generated random value is fine.
3. Cameras -> add each camera (name, location, RTSP URL). The worker picks them up within
   `WORKER_CAMERA_REFRESH_SECONDS` (30 s). RTSP credentials belong in the camera URL and are only visible to admins.
4. Enrollment -> import persons and photos. Check the persons list shows image counts.

CLI alternative: `docker compose exec backend python -m app.cli create-user alice --role operator`.

## 8. Enable CompreFace and create its API key (production engine)

CompreFace is amd64-only and heavy (adds ~3.5-4 GB RAM). It is optional: the default `opencv_sface` engine
works without it. To use CompreFace as the engine:

```bash
# 1. enable the profile for every compose call (native compose variable, read from .env)
sed -i 's/^COMPOSE_PROFILES=.*/COMPOSE_PROFILES=compreface/' .env
./scripts/ops/deploy.sh --skip-backup        # starts compreface-* (first start pulls ~2 GB; wait 2-3 min)

# 2. open the CompreFace admin UI through an SSH tunnel (it is NOT exposed publicly)
ssh -L 8001:127.0.0.1:8001 campusface@campus.example.edu
#    then browse http://localhost:8001
```

Either run the script (creates the admin user, an application "campusface" and a Face Recognition service
through CompreFace's admin REST API and prints the key; `--write-env` stores it in `.env`):

```bash
./scripts/ops/compreface-key.sh --write-env      # reads COMPREFACE_UI_PORT from .env, talks to 127.0.0.1 only
```

STATUS: the script follows CompreFace 1.2.0's documented admin API but has not been executed against a live amd64
CompreFace by the authors (no arm64 images). If a step fails it prints the HTTP body: use the UI instead.

In the UI: Sign up (first account = CompreFace admin; use a strong password), Create Application
("campusface") -> Add Service -> type **Face Recognition** -> copy the **API key**. (Optionally also a
Detection service and key.) The UI sign-up flow (tunnel to `http://<host>:8001`, create application, create Recognition service, copy the
API key into `COMPREFACE_RECOGNITION_API_KEY`) is the official, supported path. On this project's test run the admin
REST calls used by `compreface-key.sh` returned HTTP 401, and the key was created by a direct SQL insert into
CompreFace's database as a fallback. That fallback is NOT a supported procedure and no script for it exists in the
repo, so use the UI.

```bash
# 3. put the key in .env and switch the engine
sed -i 's|^COMPREFACE_RECOGNITION_API_KEY=.*|COMPREFACE_RECOGNITION_API_KEY=<paste key>|' .env
sed -i 's/^RECOGNITION_ENGINE=.*/RECOGNITION_ENGINE=compreface/' .env
./scripts/ops/deploy.sh --no-build --skip-backup
```

Important notes on switching engines:

* Embeddings are engine-specific. After switching, persons enrolled under the other engine must be
  re-enrolled/re-indexed into the new one: Admin -> Engine -> Reindex (`engine.reindex`), or re-run the bulk
  import. Sightings already stored are unaffected.
* Thresholds differ per engine. `.env.example` now ENABLES `MATCH_THRESHOLD_COMPREFACE=0.94` and
  `UNKNOWN_THRESHOLD_COMPREFACE=0.80` (they apply only while `RECOGNITION_ENGINE=compreface`). Even so, CompreFace's
  FaceNet build showed a false accept on the demo set (a non-enrolled look-alike scored 0.977): keep the review
  queue in use and calibrate on your own photos (`scripts/demo/calibrate.py`). See `docs/known-limitations.md`.
* The CompreFace healthcheck on `compreface-api` could only be written, not verified, on arm64 dev machines.
  If it flaps on your VPS check `docker compose logs compreface-api` and adjust the check in `docker-compose.yml`.
* The `compreface-core` image variant is the default FaceNet build. The `arcface-r100` variant uses InsightFace
  weights that are non-commercial/research licensed: do not enable it without legal review.
* Remove the SSH tunnel afterwards; the UI port is loopback-only in any case (`COMPREFACE_UI_PORT`).

## 9. TLS / HTTPS details

* Automatic certificates from Let's Encrypt via Caddy; state is in the `caddy_data` volume (do not delete it
  or you may hit rate limits). Renewal is automatic.
* HTTP on :80 redirects to HTTPS. HSTS, `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`
  and `Permissions-Policy: camera=(self)` (needed for the `/capture` PWA) are set by Caddy.
* Request body limits: 60 MB on API routes (multi-photo enrollment), 2 MB for the frontend; the backend
  enforces `MAX_UPLOAD_MB` per image.
* The camera-based `/capture` page and the Expo app need HTTPS (browsers only allow camera access on secure
  origins), which is one more reason not to run production on plain HTTP.
* Plain-HTTP dev: `DOMAIN=:80` in `.env`. Local HTTPS with a self-signed CA: `DOMAIN=localhost` (browser warning).

## 10. Backups and restore

```bash
./scripts/ops/backup.sh                               # manual backup now
# cron.d needs root: run this as your sudo-capable admin user (campusface has no sudo), from the repo checkout
sudo ./scripts/ops/retention-cron.sh install --user campusface   # nightly backup + daily retention (cron.d)
ls -lh /var/backups/campusface
```

Each backup holds `app.dump` (pg_dump -Fc of the app DB), `compreface.dump` (when CompreFace runs),
`minio.tar` (snapshot + enrollment bucket mirror) and a `MANIFEST` with checksums. With
`BACKUP_ENCRYPT_PASSPHRASE` set the folder is packed into an AES-256 `.tar.gpg` (and includes a copy of `.env`,
which is why it must be encrypted). Backups older than `BACKUP_KEEP_DAYS` (14) are deleted.

Backups must leave the VPS to count: copy them off-site, encrypted, e.g.
`rsync -av /var/backups/campusface/ backup-host:/srv/campusface/` or `rclone copy` to your college storage.
Biometric data in backups is subject to the same retention policy: shorten `BACKUP_KEEP_DAYS` accordingly and
remember erased persons remain in older backups until those expire (documented in `docs/risk-and-privacy.md`).

Restore (destructive; stops the app, restores data stores, restarts):

```bash
./scripts/ops/restore.sh /var/backups/campusface/campusface-20260101T020000Z.tar.gpg   # add --with-compreface to also restore compreface.dump (otherwise skipped with a warning)
```

Rehearse a restore on a scratch VPS before relying on it. After restore, `healthcheck.sh` and check the row
counts the script prints.

## 11. Data retention

Policy is configured in `.env` (days, `0` = keep forever): `RETENTION_SNAPSHOTS_DAYS=30`,
`RETENTION_RAW_EVENTS_DAYS=14`, `RETENTION_AUDIT_DAYS=365`, `RETENTION_SIGHTINGS_DAYS=180`.
The job deletes expired snapshots from MinIO and old rows, and writes a `retention.run` audit entry.

**Retention is enforced by default**: the compose stack contains a `retention` container (`cf-retention`) that runs
the job every day at `RETENTION_RUN_HOUR_UTC` (default 03:00 UTC), so no host cron is needed. `healthcheck.sh` warns
if no `retention.run` audit entry exists for the last 48 hours. The cron installer below is optional for retention and
is still what schedules the nightly **backup**.

```bash
./scripts/ops/retention-cron.sh run --dry-run        # what would be deleted
./scripts/ops/retention-cron.sh run                  # delete now
sudo ./scripts/ops/retention-cron.sh install         # run as the sudo-capable admin user, not campusface; daily at RETENTION_RUN_HOUR_UTC, logs in /var/log/campusface/
```

Right-to-erasure for a person: dashboard (admin) -> person -> Delete / Erase, or
`docker compose exec backend python -m app.cli erase-person <person_id|person_code> --yes`.

## 12. Upgrades

```bash
cd ~/campusface
./scripts/ops/deploy.sh --pull          # git pull --ff-only, pre-upgrade backup, rebuild, migrate, restart, smoke test
```

Roll back: `git checkout <previous tag/commit>` then `./scripts/ops/deploy.sh --skip-backup`; if a migration
must be undone, restore the pre-upgrade backup with `restore.sh`. Pin and test image tags before bumping
`postgres`, `redis`, `caddy` or `COMPREFACE_VERSION`. Postgres major upgrades need dump/restore, not a tag bump.

## 13. Operations cheat sheet

```bash
docker compose ps                                    # health of every service
docker compose logs -f --tail=100 backend worker     # structured JSON logs
docker compose exec backend python -m app.cli reset-password admin
docker stats --no-stream                             # memory per container
./scripts/ops/healthcheck.sh                         # smoke test
```

Metrics: Prometheus-format metrics are served by the backend at `/metrics` on the internal network only
(Caddy returns 404 publicly). Point a Prometheus/Grafana Agent that runs on the same docker network at
`http://backend:8000/metrics` (send `Authorization: Bearer $METRICS_TOKEN` if you set that variable).
No Prometheus container is shipped in the MVP: STUB: add one to compose when you need dashboards/alerts.

Memory budget (limits in `docker-compose.yml`, 8 GB host): postgres 768M, redis 320M, minio 512M,
backend 1.5G, worker 1.5G, rq-worker 768M, frontend 512M, gateway 192M (about 6 GB ceiling; real use is far
lower). With CompreFace add: api 2.5G, core 2G, admin 1.25G, db 384M, fe 128M. These are ceilings, so the
sum can exceed RAM: keep the swap file, and lower `COMPREFACE_API_JAVA_OPTS` (e.g. `-Xmx1g`) and `WORKER_MAX_CAMERAS`
if `docker stats` shows pressure. Do not run the CompreFace profile on a host with less than 8 GB.

## 14. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| Browser shows certificate error / Caddy logs `acme` errors | DNS not pointing to the VPS, port 80/443 blocked (`ufw status`, cloud firewall), or rate-limited. `docker compose logs gateway`. Test with `DOMAIN=:80` temporarily. |
| `deploy.sh`: "unreplaced CHANGE_ME secrets" | run `scripts/gen-env.sh` on a fresh checkout, or replace them by hand. |
| backend container restarts, log says production config problems | `.env` has CHANGE_ME/short JWT/`*` CORS. The message lists the exact variable. |
| `migrate` exits non-zero | `docker compose logs migrate`; usually the DB password in `.env` changed after the volume was created. |
| `/health` returns `degraded` | db up but engine/redis/storage not ready: read the `checks` block. With `compreface`, the API key is missing or the CompreFace stack is still starting. |
| Login works but the dashboard bounces to /login | `COOKIE_SECURE=true` on plain HTTP, or wrong `DOMAIN`/`CORS_ORIGINS`. Use HTTPS. |
| 429 responses | rate limits (`RATE_LIMIT_LOGIN`, `RATE_LIMIT_RECOGNIZE`, `RATE_LIMIT_DEFAULT`); behind Caddy `TRUSTED_PROXY_HOPS=1` must stay 1 so the real client IP is used. |
| Camera shows offline in the dashboard | RTSP URL/credentials wrong or unreachable from the VPS (`docker compose exec worker python -c ...` / `ffprobe <url>`); cameras on the college LAN need a VPN/site-to-site tunnel (WireGuard) since a cloud VPS cannot reach private RTSP addresses. Try `RTSP_TRANSPORT=tcp`. |
| Worker healthy but no sightings | face smaller than `MIN_FACE_SIZE`, blurry (`BLUR_THRESHOLD`), or below `UNKNOWN_THRESHOLD`; check the review queue and `docker compose logs worker`. |
| CompreFace containers OOM-killed (`docker inspect -f '{{.State.OOMKilled}}'`) | lower `COMPREFACE_API_JAVA_OPTS`, add swap, or use a bigger VPS. |
| `compreface-api` unhealthy for minutes after first start | normal on first boot (JVM + DB migrations, `start_period` 120 s); wait, then check logs. |
| MinIO image pull fails | `bitnamilegacy/minio` is a frozen mirror; mirror it into your own registry or switch to another S3 store (only `MINIO_ENDPOINT`/keys matter). |
| Disk full | `docker system df`, `du -sh /var/backups/campusface`; lower `BACKUP_KEEP_DAYS` and snapshot retention; `docker image prune`. |
| Every API call returns `403 PASSWORD_CHANGE_REQUIRED` | account has a temporary password: `POST /api/v1/auth/change-password` (see README); the first admin login must do this before anything else. |
| backend refuses to start: `METRICS_TOKEN must be set` | production requires it; `scripts/gen-env.sh` generates one for new installs, add `METRICS_TOKEN=<random>` to an existing `.env`. Prometheus then scrapes the backend over the internal network with `Authorization: Bearer <token>`. |
| Lost admin password | `docker compose exec backend python -m app.cli reset-password admin`. |

## 15. Scale-up and GPU notes

* Planning figure for one 4 vCPU / 8 GB box: **about 10 cameras at 720p and `FRAME_SAMPLE_RATE=2`** with the SFace engine
  (measured ~12% of one core and ~23 ms detection per 720p camera on arm64, extrapolated, not stress-tested; the worker is
  capped at 2 CPUs / 1.5 GB). Frames are fully decoded before sampling, so use the cameras' sub-streams or lower
  resolution: 1080p H.264 decode will dominate. With CompreFace on the same host plan for fewer (roughly 4-6).
  More cameras: raise `FRAME_SAMPLE_RATE` only if needed, shard cameras across several worker hosts
  (each worker takes a camera subset), and give CompreFace its own VM.
* GPU: CompreFace publishes `-gpu` core images (NVIDIA only). On a GPU host replace the `compreface-core` image
  tag with the GPU variant and add a `deploy.resources.reservations.devices` GPU reservation. UNVERIFIED here:
  no GPU hardware was available during development.
* Above ~50k enrolled faces the in-memory numpy search of the `opencv_sface` engine should move to pgvector/FAISS
  (see `docs/known-limitations.md`). CompreFace scales independently.
* Postgres/Redis/MinIO are single instances without replication (MVP). For HA use managed Postgres/S3 and point
  `POSTGRES_HOST`/`MINIO_ENDPOINT` at them.
* Not included (needs your input): off-site backup target, monitoring/alerting stack, WAF, SSO.
