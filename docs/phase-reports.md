# Phase reports

One section per phase. Results are from real runs on the local arm64 Mac (Colima, opencv_sface engine) unless
stated. Final verification run (2026-12-22): backend pytest 197 passed / 9 skipped (integration, need a live stack),
ruff clean; worker pytest 46 passed; frontend `pnpm lint`, `pnpm test` (6 passed), `pnpm build` OK; mobile
`tsc --noEmit` OK; stack healthy (`scripts/ops/healthcheck.sh` HEALTHY); `scripts/demo/run_demo.sh` 16/16 checks.
Not run on a real Ubuntu VPS, no physical phone, CompreFace only under Rosetta (see `known-limitations.md`).

## Phase 1: Discovery and architecture
* **Goal:** design the system before code.
* **Files:** `docs/architecture.md`, `api-spec.md`, `db-schema.md`, `risk-and-privacy.md`, `contracts.md`, `research-notes.md`.
* **Steps:** survey engines (CompreFace, SFace, InsightFace licensing), define the pluggable engine interface, data model, API, privacy controls.
* **Commands:** none (documentation).
* **Checks:** docs cross-checked against code during QA rounds.
* **Done criteria:** met.
* **Handoff:** the engine interface in `apps/backend/app/recognition/base.py` is the contract.

## Phase 2: Repo bootstrap and infra
* **Goal:** monorepo, compose with healthchecks, env, Makefile.
* **Files:** `docker-compose.yml`, `.env.example`, `Makefile`, `apps/backend/{Dockerfile,alembic/**}`, `infra/**`.
* **Steps:** services gateway, frontend, backend, worker, rq-worker, retention, postgres, redis, minio, profiles `compreface` and `dev`.
* **Commands:** `make env models up-dev ps health`.
* **Checks:** all containers healthy; `/health` -> `{"status":"ok","db":"ok","redis":"ok","storage":"ok","engine":{"name":"opencv_sface","ok":true}}`; CompreFace UI answered 200 on :8001 (Rosetta).
* **Done criteria:** met (CompreFace reachable only under emulation).
* **Handoff:** mediamtx has no healthcheck by design (scratch image).

## Phase 3: Enrollment and person management
* **Goal:** persons, images, engine enrollment, bulk import.
* **Files:** `app/services/{persons,enrollment}.py`, `app/api/{persons,enrollment}.py`, `scripts/bulk_enroll.py`, frontend enrollment/persons pages.
* **Steps:** consent timestamp, 1-5 images, duplicate-image and cross-identity duplicate handling, erase (right to erasure).
* **Commands:** `apps/backend/.venv/bin/python apps/backend/scripts/bulk_enroll.py --help`.
* **Checks:** unit tests; demo enrollment: 6 people / 18 images, re-run reports 18 `duplicate`, 0 failed.
* **Done criteria:** met.
* **Handoff:** cross-identity duplicates are refused unless `?force=true`.

## Phase 4: Mobile sample recognition
* **Goal:** capture/upload/result from phone.
* **Files:** `apps/mobile/**`, `apps/frontend/src/app/capture`, `app/api/recognize.py`.
* **Steps:** recognize endpoint with quality gate, unknown handling, sighting `source=mobile_camera`.
* **Commands:** `cd apps/mobile && npx tsc --noEmit`; PWA at `/capture`.
* **Checks:** demo: known recall 1.00 (18/18), 0 wrong, 0/8 unknown probes misidentified (after removing QA leftover persons); unknowns show "Unknown / Needs review". Expo app was type-checked only, not run on a device.
* **Done criteria:** met except physical-device test.
* **Handoff:** PWA camera needs HTTPS or localhost.

## Phase 5: CCTV/RTSP ingestion and tracking
* **Goal:** worker reading cameras from DB.
* **Files:** `apps/worker/**`, camera API/UI.
* **Steps:** sampling, YuNet detect, size/blur filters, tracking, crops to recognition, reconnect with backoff, heartbeats.
* **Commands:** `make up-dev`, `make demo` (file://), `make demo-rtsp` (via mediamtx).
* **Checks:** worker pytest 46 passed; demo RTSP phase: sightings with camera+timestamp, dedup violations 0, merged sightings hit_count>1. QA separately verified true RTSP through mediamtx and reconnect.
* **Done criteria:** met.
* **Handoff:** about 10 cameras at 720p/2 fps per 4 vCPU is an extrapolation.

## Phase 6: Dashboard, search and timeline
* **Goal:** operator UI.
* **Files:** `apps/frontend/**`, stats/sightings/review APIs.
* **Steps:** overview, live, sightings filters, person profile and timeline, review queue, cameras, audit.
* **Checks:** frontend lint/test/build pass; QA Playwright flows; timeline for a demo person shows mobile and CCTV entries with location and time.
* **Done criteria:** met.
* **Handoff:** snapshots only via `/snapshots/{id}`, each view audited.

## Phase 7: Security, hardening and VPS deployment
* **Goal:** JWT/RBAC, limits, HTTPS, backups, retention.
* **Files:** `app/core/security.py`, `ratelimit.py`, `app/services/{audit,retention}.py`, `infra/**`, `docker-compose.prod.yml`, `scripts/ops/**`, `docs/deployment-vps.md`.
* **Commands:** `COMPOSE_MODE=dev scripts/ops/healthcheck.sh`, `backup.sh`, `restore.sh --yes`, `retention-cron.sh install`.
* **Checks:** auth/rbac/audit/retention unit tests; backup and restore round trip verified in the local stack (row counts preserved); retention verified live (back-dated sighting purged with MinIO object); 401 without token, `/metrics` and `/internal` not exposed by gateway.
* **Done criteria:** partially met. Prod compose, real Caddy ACME HTTPS and `bootstrap-vps.sh` were never run on a fresh Ubuntu VPS.
* **Handoff:** do a dry-run deploy on the VPS first; set `BACKUP_ENCRYPT_PASSPHRASE`.

## Phase 8: Testing, demo and handover
* **Goal:** tests, e2e demo, docs.
* **Files:** `scripts/demo/**`, `scripts/seed.py`, `apps/backend/tests/**`, `README.md`, `docs/known-limitations.md`, this file.
* **Commands:** see Quick start in `README.md`.
* **Checks:** numbers at the top of this file. CompreFace engine on the demo set: 15/16 (one impostor false accept at raw similarity 0.977, documented).
* **Done criteria:** met for the default engine; CompreFace accuracy caveat open.
* **Handoff:** the demo needs ~60 s between runs (login rate limit) and a clean persons list: delete QA test persons first, otherwise probes can match them.
