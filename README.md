# CampusFace

Consented campus face recognition and movement logging. Enroll students and teachers from their
original photos, recognize them from a phone camera or CCTV/RTSP streams, and log where they were seen
(person, camera/location, time, confidence, snapshot). Dashboard with live sightings, person search,
last-seen location, movement timeline, a manual review queue for low-confidence matches, cameras and an
audit trail. For authorized, consented, institution-run use only (see `docs/risk-and-privacy.md`).

```
[Enrollment photos] -> [Enrollment API] -> [engine gallery]
[Mobile / PWA / CCTV RTSP] -> [Worker: capture, detect, quality filter, track/dedup] -> [Recognition API]
   -> [Decision: MATCH / UNKNOWN thresholds] -> [Postgres sightings + MinIO snapshots] -> [Dashboard / Search API]
```

```mermaid
flowchart LR
  E[Enrollment photos] --> EA[Enrollment API] --> G[(Engine gallery: CompreFace or SFace vectors)]
  M[Mobile app / PWA] --> R[Recognition API]
  C[CCTV RTSP] --> W[Worker: OpenCV/FFmpeg, detect, quality, track, dedup] --> R
  R --> D[Decision: MATCH / UNKNOWN thresholds] --> S[(Postgres sightings + MinIO snapshots)]
  S --> UI[Dashboard / Search / Review]
```

Services (Docker Compose): `gateway` (Caddy), `frontend` (Next.js), `backend` (FastAPI), `worker` (RTSP ingestion),
`rq-worker`, `retention` (daily purge sidecar), `postgres`, `redis`, `minio`, and optionally `compreface-*`
(profile `compreface`) and `mediamtx` + `mock-streamer` (profile `dev`).

Recognition engines are pluggable (`RECOGNITION_ENGINE`):

| Engine | Use | Notes |
|---|---|---|
| `opencv_sface` (default) | local dev, demo, fallback | OpenCV YuNet detector + SFace embeddings (Apache-2.0/MIT models), vectors in Postgres, in-memory numpy search. Runs on arm64 and x86. |
| `compreface` | VPS production default | Self-hosted CompreFace REST 1:N. amd64 only (no official arm64 images). See "CompreFace" below. |

## Prerequisites

* Docker with Compose v2 (Docker Desktop, Colima, or Docker Engine on Ubuntu), `make`, `openssl`, `curl`.
* For the demo scripts and tests: Python 3.12 via [uv](https://docs.astral.sh/uv/) and `ffmpeg`.
* About 6 GB free disk for images; the optional CompreFace profile adds ~4 GB RAM and ~2 GB of images.

## Quick start (local, about 10 minutes)

```bash
make env          # creates .env with generated secrets; prints the bootstrap admin password
make models       # downloads YuNet + SFace ONNX models (~40 MB) into ./models
make up           # builds and starts the default stack (opencv_sface engine)
make ps           # wait until everything is healthy (first build takes a few minutes)
make health       # -> {"status":"ok","checks":{"db":"ok","redis":"ok",...}}
```

Open <http://localhost:8080> (the gateway). Log in as `admin` with the password `make env` printed (also in
`.env` as `ADMIN_BOOTSTRAP_PASSWORD`). The API enforces a password change for that account:
`POST /api/v1/auth/change-password` (the dashboard/`curl` below). Until it is changed, every other endpoint
answers `403 PASSWORD_CHANGE_REQUIRED`.

Other URLs: dashboard `http://localhost:8080/`, PWA capture page `http://localhost:8080/capture`,
API docs `http://localhost:8080/docs` (disabled in production unless `ENABLE_DOCS=true`), OpenAPI JSON
`/openapi.json`, backend direct `http://localhost:8000` (dev only).

### Backend/worker dev environment (tests, demo scripts)

```bash
cd apps/backend && uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e '.[dev]' && cd ../..
cd apps/worker  && uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e '.[dev]' && cd ../..
make test         # backend unit tests (SQLite + fakeredis, no containers needed)
make test-worker
```

### Seed and demo

```bash
make up-dev                       # adds mediamtx (RTSP server) + mock-streamer
export ALLOW_DEMO_SEED=true       # the seed creates users with a PUBLIC demo password: demos only
make seed                         # demo_admin / demo_operator / demo_viewer (password DemoPass!2345) + 4 cameras
make demo                         # full e2e: enroll sample people, recognize probes via the mobile endpoint,
                                  # let the worker process looping mock videos (file://), print a timeline
make demo-rtsp                    # same, but the cameras read real RTSP streams through mediamtx
```

The first `make demo` builds test data in `data/demo` from the public LFW benchmark (a ~230 MB download,
local testing only; no real people's data). It ends with `N/N checks passed`; any `FAILED:` line explains
which acceptance check failed. Demo requests back off automatically when the rate limiter answers 429.
Note: when the bootstrap admin still has to change its password and no `demo_admin` exists, `make seed`
changes the bootstrap admin's password to the demo password (printed). `scripts/demo/calibrate.py` prints
genuine/impostor score distributions for threshold calibration.

## Using it

1. **Cameras**: Dashboard -> Cameras: add `camera_id/name/location/rtsp_url` (or `file:///data/mock-videos/<x>.mp4`
   for mocks). The worker picks changes up within 30 s. Kind `mobile` entries are locations for phone captures.
2. **Enrollment**: Dashboard -> Enrollment (or `Persons -> New`): create a person (code, name, role, department)
   and upload 1-5 photos with exactly one face. Bulk import of `/enrollment/students/<id_name>/*.jpg` and
   `/enrollment/teachers/<id_name>/*.jpg`:
   `apps/backend/.venv/bin/python apps/backend/scripts/bulk_enroll.py --help` (`--dry-run`, `--strict`) or the
   admin Enrollment page. A face already enrolled under another person is **refused** (`POSSIBLE_DUPLICATE_IDENTITY`)
   unless `?force=true` is sent.
3. **Mobile**: PWA at `/capture` (camera needs HTTPS or localhost) or the Expo app in `apps/mobile`
   (`cd apps/mobile && npm install && npx expo start`, server URL `http://<LAN-IP>:8080`). Pick the location, take a
   photo: result is *Identified*, or *Unknown / Needs review* with confidence.
4. **Dashboard**: Live (latest sightings), Sightings (filter by person/role/camera/date/confidence), Persons
   (search, profile with last-seen and movement timeline), Review (needs_review and unknown queue), Cameras
   (status), Audit (admin).
5. **Review queue rules**: `needs_review` sightings can be confirmed, reassigned to another person, or rejected.
   `unknown` sightings can only be reassigned or rejected (confirm needs a suggested person, so it returns 409).
   Notes typed in the review box are stored in the audit entry.

Roles: `viewer` (read), `operator` (enroll, recognize, review), `admin` (users, erase, audit, retention, engine).

## API examples

```bash
B=http://localhost:8080/api/v1
TOKEN=$(curl -s $B/auth/login -H 'content-type: application/json' \
  -d '{"username":"demo_operator","password":"DemoPass!2345"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
H="Authorization: Bearer $TOKEN"

# create a person and enroll photos (1-5 files)
curl -s $B/persons -H "$H" -H 'content-type: application/json' \
  -d '{"person_code":"S2001","name":"Asha Patel","role":"student","department":"CS"}'
curl -s $B/persons/<person_id>/images -H "$H" -F files=@1.jpg -F files=@2.jpg      # add ?force=true to override a duplicate-identity refusal

# recognize a mobile photo (rate limited: 30/min per user)
curl -s $B/recognize -H "$H" -F image=@probe.jpg -F location="Library"
# -> {"status":"identified","display":"Identified","person":{...},"confidence":0.93,"location":"Library",...}
# unknown -> {"status":"unknown","display":"Unknown / Needs review",...}

# last seen, movement timeline, sightings, review queue
curl -s $B/persons/<person_id>/last-seen -H "$H"
curl -s "$B/persons/<person_id>/timeline" -H "$H"
curl -s "$B/sightings?role=student&min_confidence=0.8&limit=20" -H "$H"
curl -s $B/review -H "$H"
curl -s -X POST $B/review/<sighting_id>/confirm -H "$H" -H 'content-type: application/json' -d '{"note":"checked"}'

# snapshots only via the auth-checked endpoint (every view is audited as snapshot.view)
curl -s $B/snapshots/<sighting_id> -H "$H" -o snap.jpg
```

Full reference: `docs/api-spec.md`, interactive Swagger at `/docs` (dev), machine-readable `/openapi.json`.
Prometheus metrics: backend `/metrics` (not routed by Caddy; `METRICS_TOKEN` bearer, mandatory in production),
worker `:9100/metrics` (frames, faces, rejects, detect latency histogram, reconnects, sampler lag, camera up).

## Key configuration (`.env`, see `.env.example`)

`RECOGNITION_ENGINE`, `MATCH_THRESHOLD` (0.80) / `UNKNOWN_THRESHOLD` (0.60) with per-engine overrides
(`*_COMPREFACE`, `*_SFACE`), `MIN_FACE_SIZE`, `BLUR_THRESHOLD`, `FRAME_SAMPLE_RATE` (2/s),
`DEDUP_WINDOW_SECONDS` (30), `RETENTION_*_DAYS`, `RATE_LIMIT_*`, `CORS_ORIGINS`, secrets
(`JWT_SECRET`, `SERVICE_TOKEN`, `POSTGRES_PASSWORD`, ...). Decision rule: confidence >= MATCH -> identified;
[UNKNOWN, MATCH) -> needs_review; < UNKNOWN -> unknown. Defaults are for the SFace engine; **re-calibrate on
your own enrollment photos** (`scripts/demo/calibrate.py`).

## CompreFace (production engine on the VPS)

```bash
# .env: COMPOSE_PROFILES=compreface  and  RECOGNITION_ENGINE=compreface
make up-compreface                     # or scripts/ops/deploy.sh on the VPS
scripts/ops/compreface-key.sh --write-env   # creates the CompreFace admin/app/recognition key via its REST API
# then: Admin -> Engine -> Reindex (re-enrolls stored photos into CompreFace)
```

`compreface-key.sh` is written against CompreFace's documented admin API but could not be executed on this
arm64 machine; the manual UI steps (identical result) are in `docs/deployment-vps.md` section 8.
`.env.example` ships CompreFace-specific thresholds (`MATCH 0.94 / UNKNOWN 0.80`) because its FaceNet build has
a measured false accept at the default threshold: read `docs/known-limitations.md`.

## Deploy on a VPS

Ubuntu 22.04/24.04, 4 vCPU / 8 GB RAM, a domain pointing at the server: follow `docs/deployment-vps.md`
(`scripts/ops/bootstrap-vps.sh`, `scripts/ops/deploy.sh`, Caddy automatic HTTPS, `backup.sh`/`restore.sh`,
`healthcheck.sh`). Production sets `ENV=production` (refuses placeholder secrets, requires `METRICS_TOKEN`),
Secure cookies, a locked CORS allowlist, and disables `/docs`. Retention runs daily in the `retention`
container; backups are scheduled with `sudo scripts/ops/retention-cron.sh install`.

## Repository map

`apps/backend` FastAPI + Alembic + recognition engines, `apps/worker` RTSP ingestion, `apps/frontend` Next.js
dashboard + `/capture` PWA, `apps/mobile` Expo sample, `infra/` Caddy/mediamtx config, `scripts/ops` deploy/backup,
`scripts/demo` + `scripts/seed.py` demo, `docs/` architecture, API, DB schema, privacy, deployment, limitations.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `docker compose` build: `docker-credential-desktop not found` | Remove `"credsStore": "desktop"` from `~/.docker/config.json` (Colima has no Desktop helper), or use `DOCKER_CONFIG=<dir with a plain config.json>`. |
| `make up` fails on missing models | `make models` first (needs internet; checksums are verified). |
| Backend not healthy / `/health` degraded | `docker compose logs backend migrate`; `checks` in `/health` names the failing part (db, redis, storage, engine). |
| Every API call returns `403 PASSWORD_CHANGE_REQUIRED` | The account still has a temporary password: `POST /auth/change-password` (allowed) or run `make seed` for the demo users. |
| Login returns 429 / recognize returns 429 | Rate limits (5 logins/min per IP, 30 recognitions/min per user). Wait a minute; demo scripts retry automatically. |
| `unknown` for people who are enrolled | Wrong thresholds for the engine, poor photo, or the gallery is empty: `POST /enrollment/reindex` (admin). If the engine gallery is not loaded, recognition now answers `503 GALLERY_NOT_READY` instead of logging unknowns; retry. |
| Camera stays offline | URL/credentials wrong or unreachable from the container; test `docker compose exec worker ffprobe <url>`; try `RTSP_TRANSPORT=tcp`; file mocks must be under `data/mock-videos`. Worker logs `capture_connected` / `capture_recovered downtime_seconds=`. |
| Worker healthy but no sightings | Faces below `MIN_FACE_SIZE`, blurry (see `worker_faces_rejected_total{reason}`), or below `UNKNOWN_THRESHOLD`. |
| `/capture` camera does not start | Browsers require HTTPS or localhost for camera access. |
| Enrollment says `POSSIBLE_DUPLICATE_IDENTITY` | The face already matches another person; fix the folder/person, or resubmit with `?force=true` if truly intended. |
| Demo fails with `rate limited` | Re-run after a minute; do not run many manual recognitions as `demo_operator` while the demo runs. |
| Backend container restarts after `alembic` errors | Migrations run in the one-shot `migrate` service: `docker compose logs migrate`. Re-run with `make migrate`. Never edit applied revisions; add a new one. |
| CompreFace will not start on an Apple Silicon Mac | No official arm64 images; it runs only under Rosetta (slow, 3+ GB RAM). Use `RECOGNITION_ENGINE=opencv_sface` locally and CompreFace on the amd64 VPS. |
| RTSP stream opens but frames are garbled or drop | Use TCP transport (`RTSP_TRANSPORT=tcp`), prefer H.264 sub-streams, check with `ffprobe -rtsp_transport tcp <url>`. H.265/HEVC works only if the container FFmpeg has the decoder. Worker reconnects with backoff and logs `capture_recovered`. |
| Many `needs_review` or low confidence | Raise photo quality (frontal, 3-5 images, varied light), then calibrate thresholds with `scripts/demo/calibrate.py`; do not lower `MATCH_THRESHOLD` blindly (more false accepts). |
| Disk fills up | `docker system df`, `docker image prune`; lower `RETENTION_*_DAYS`. |

More operational problems (HTTPS, CompreFace memory, backups): `docs/deployment-vps.md` section 14.

## Documentation

`docs/architecture.md`, `docs/api-spec.md`, `docs/db-schema.md`, `docs/risk-and-privacy.md`,
`docs/deployment-vps.md`, `docs/known-limitations.md`, `docs/phase-reports.md`, `docs/research-notes.md`, `docs/contracts.md`.
