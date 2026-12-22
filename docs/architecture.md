# architecture.md

## 1. Purpose and scope
Consented campus face recognition and movement logging. Enrolled students/teachers (1-5 original photos each) are recognized from mobile-camera captures and CCTV/RTSP streams; each recognition becomes a sighting (person, camera/location, time, confidence, snapshot). Operators search people, see last-seen and movement timelines, and review low-confidence matches. Binding details: `contracts.md`.

## 2. Component view
```
 Enrollment photos -> Backend (Enrollment API) -> Engine.enroll_face -> CompreFace subject/face store   (engine=compreface)
                                                                    \-> face_embeddings in Postgres     (engine=opencv_sface)
                                   \-> MinIO enrollment/* + person_images rows

 Mobile (Expo / PWA /capture) -HTTPS-> Caddy -> Backend POST /recognize --------------------+
 CCTV RTSP / mock video -> Worker (OpenCV+FFmpeg capture, YuNet detect, quality filter,      |
    IoU tracker/best crop) -> Redis/RQ job -> rq-worker -> Backend POST /internal/recognize-crop
                                                                                              v
        services.sightings.record_recognition: engine.identify -> decision(thresholds)
        -> dedup (Redis, DB fallback) -> Postgres (sightings, raw events) + MinIO (snapshots)
                                                                                              v
        Next.js dashboard (live, persons, timeline, review, cameras, audit) via Caddy -> Backend REST
```
Services (compose): gateway(Caddy) -> frontend(Next.js), backend(FastAPI, Gunicorn+Uvicorn), worker + rq-worker, postgres, redis, minio, optional compreface stack (profile `compreface`), mediamtx + mock-streamer (profile `dev`).

## 3. Key decisions and justifications
1. Pluggable engine behind `RecognitionEngine` (contracts s6). `compreface` is the VPS default (specified stack, REST 1:N, managed subjects). `opencv_sface` (YuNet + SFace via OpenCV) is a license-clean, arm64-native engine for local E2E and fallback. Reason: CompreFace has no arm64 image; SFace in-memory search is adequate for campus galleries (20k x 128 matmul is sub-millisecond).
2. Normalized confidence so thresholds are engine-agnostic (contracts s3).
3. Detection and quality filtering happen in the worker before recognition: no CPU wasted on blurry/small faces; CompreFace gets one good crop per track per interval.
4. Single sighting write path (`record_recognition`) for mobile and CCTV: identical decision, dedup, audit, snapshot behavior.
5. RQ between worker and backend: decouples capture latency from recognition latency; retry and backpressure. Worker never touches Postgres/MinIO; it holds only SERVICE_TOKEN.
6. Live feed by polling (3 s), not WebSockets: simpler, proxies cleanly. Upgrade path: SSE/WebSocket with Redis pub/sub.
7. Snapshots only via authenticated backend endpoint; MinIO has no public policy and no Caddy route.
8. Sync SQLAlchemy 2.x + psycopg3; recognition is CPU-bound so async buys little.
9. Unknowns stored as sightings with a crop for review; no templates retained; never auto-enrolled.
10. Worker is a separate package/image and does not import backend (small duplicated quality code on purpose).

## 4. Data flows
- Enrollment: upload 1-5 images -> validate type/size -> SHA-256 dedup -> engine.enroll_face (exactly one face) -> original to MinIO -> `person_images` (+ `face_embeddings` for sface) -> bump Redis `faceindex:version`. Duplicate image reported `duplicate`; match to another person >= MATCH_THRESHOLD -> `possible_duplicate_identity` warning.
- Mobile: operator login -> capture -> `POST /recognize` -> quality gate -> identify largest face -> decide -> dedup (not for mobile unknowns) -> sighting `source=mobile_camera` with chosen camera/location -> result card ("Unknown / Needs review" when applicable).
- CCTV: supervisor syncs cameras -> capture thread samples FRAME_SAMPLE_RATE -> YuNet -> quality -> tracker -> best crop -> RQ -> backend -> decision/dedup/persist; heartbeat updates camera status. Same (person, camera) within 30 s only bumps `last_seen_at`/`hit_count`.
- Review: needs_review/unknown queue -> confirm/reassign/reject -> audit.

## 5. Performance budget (4 vCPU / 8 GB, no GPU)
- Memory: postgres ~300 MB, redis ~50 MB, minio ~300 MB, backend ~500-700 MB, frontend ~200 MB, worker ~300 MB + ~60 MB/camera, CompreFace stack ~3.5 GB with JAVA_OPTS caps; fits 8 GB.
- CPU: YuNet ~10-20 ms/frame at 640 px; 1 camera at 2 fps ~0.05 core. CompreFace CPU recognition ~150-400 ms per crop. Tracker + interval gating bound calls to a few per minute per camera.
- Envelope: ~4-6 cameras on 4 vCPU with CompreFace on CPU. Beyond: GPU CompreFace images, separate worker hosts sharded by camera, ArcFace-class models on GPU, pgvector/FAISS above ~50k embeddings.
- Decode dominates with high-res RTSP: use camera sub-streams (640x360 to 1280x720, 5-10 fps).

## 6. Security architecture (details in risk-and-privacy.md)
TLS at Caddy (Let's Encrypt); no published ports except 80/443; JWT + RBAC; service token only on `/internal/*`; Redis-backed rate limits; CORS allowlist; Pydantic validation; upload decode verification and EXIF stripping on stored crops; audit log; retention job; encrypted backups.

## 7. Observability
structlog JSON; backend `/metrics` and worker `:9100`; `/health` aggregates dependency checks; compose healthchecks everywhere. Prometheus not shipped in MVP compose (optional sample `infra/prometheus.yml`).

## 8. Repo layout
```
/apps/backend   FastAPI (file-level layout: contracts s10)
/apps/frontend  Next.js App Router (+ /capture PWA page)
/apps/mobile    Expo TypeScript sample
/apps/worker    RTSP ingestion + RQ jobs
/infra          Caddyfile, mediamtx.yml, docker-compose.prod.yml
/docs           architecture, api-spec, db-schema, risk-and-privacy, contracts, deployment-vps, known-limitations
/scripts        seed.py, ops/ (deploy, backup, restore, retention cron, healthcheck), demo/
/data           gitignored: enrollment samples, mock videos
docker-compose.yml  .env.example  Makefile  README.md
```

## 9. Testing strategy
Unit: decision boundaries, calibration, dedup (Redis, DB fallback, race), sighting recording, enrollment duplicates, RBAC matrix, auth/lockout, retention, worker tracker/quality. Engine tests: sface with fixtures (skip if models absent); compreface via mocked HTTP (respx). Integration (demo): compose flow enrolling sample persons, mobile recognize, mock RTSP via mediamtx, timeline assertions.
