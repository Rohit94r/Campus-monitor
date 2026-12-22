# contracts.md - BINDING implementation contract

Every builder codes against this file. If something here is wrong or impossible, report it in your result notes; do not silently diverge. Companion docs: `architecture.md`, `api-spec.md`, `db-schema.md`, `risk-and-privacy.md`.

## 1. Services, containers, ports

Compose project name: `campusface`. All services share network `internal`; only `gateway` publishes host ports.

| Service | Container | Image / build | Internal port | Published | Profile | Healthcheck |
|---|---|---|---|---|---|---|
| gateway | `cf-gateway` | `caddy:2` + `infra/Caddyfile` | 80, 443 | 80, 443 (dev: `GATEWAY_HTTP_PORT`=8080 -> 80) | default | `wget -qO- http://localhost:80/healthz` (Caddy `respond /healthz 200`) |
| frontend | `cf-frontend` | `apps/frontend/Dockerfile` (Next standalone) | 3000 | none | default | `wget -qO- http://localhost:3000/api/health` |
| backend | `cf-backend` | `apps/backend/Dockerfile` | 8000 | none (dev override may publish 8000) | default | `GET /health` (python urllib in image, no curl dependency) |
| worker | `cf-worker` | `apps/worker/Dockerfile` | none | none | default | Python script `python -m worker.healthcheck` (checks heartbeat file mtime < 60 s) |
| rq-worker | `cf-rq-worker` | same image as `worker`, cmd `rq worker recognition` | none | none | default | `rq info` / pid check |
| postgres | `cf-postgres` | `postgres:16-alpine` | 5432 | none | default | `pg_isready` |
| redis | `cf-redis` | `redis:7-alpine` (`--requirepass`) | 6379 | none | default | `redis-cli -a $REDIS_PASSWORD ping` |
| minio | `cf-minio` | `minio/minio` | 9000 (S3), 9001 (console) | none (console reachable only via `docker compose port` / SSH tunnel; never via Caddy) | default | `mc ready local` or `curl /minio/health/live` |
| minio-init | `cf-minio-init` | `minio/mc` one-shot | - | - | default | creates bucket `MINIO_BUCKET`, no public policy |
| compreface-db | `cf-compreface-db` | `postgres:16-alpine` (separate DB, NOT the app DB) | 5432 | none | `compreface` | pg_isready |
| compreface-admin / -api / -fe / -core | `cf-compreface-*` | `exadel/compreface-*` pinned tag (`COMPREFACE_VERSION`, default 1.2.0) | api 8080, fe 80 | none | `compreface` | HTTP check on api |
| mediamtx | `cf-mediamtx` | `bluenviron/mediamtx` | RTSP 8554 | 8554 (dev only) | `dev` | tcp 8554 |
| mock-streamer | `cf-mock-streamer` | `linuxserver/ffmpeg` or repo-built | - | - | `dev` | - (loops files in `data/mock-videos/` to `rtsp://mediamtx:8554/<cam>` via ffmpeg `-re -stream_loop -1 -c copy -f rtsp -rtsp_transport tcp`) |

Profiles: default (no profile) = Mac-runnable stack with `RECOGNITION_ENGINE=opencv_sface`. `--profile compreface` adds CompreFace (VPS default; set `RECOGNITION_ENGINE=compreface`). `--profile dev` adds mediamtx + mock-streamer. Makefile targets: `make up` (default), `make up-compreface`, `make up-dev`, `make up-all`, `make down`, `make logs`, `make test`, `make seed`, `make demo`.

Caddy routing (`infra/Caddyfile`, domain = `DOMAIN`):
- `/api/*`, `/health`, `/metrics` (metrics blocked externally; only internal scrape) -> `backend:8000`
- `/internal/*` NOT routed (worker talks to backend over the internal network directly).
- everything else -> `frontend:3000`
- `DOMAIN=localhost` in dev gives Caddy internal TLS; `DOMAIN=:80` for plain HTTP dev. HSTS, `X-Content-Type-Options`, `Referrer-Policy: no-referrer`, `Permissions-Policy: camera=(self)` (needed for /capture) set by Caddy.
- Backend root path: all REST under `/api/v1`. Backend also serves `/health`, `/metrics`, `/docs`, `/openapi.json` (docs/openapi disabled when `ENV=production` unless `ENABLE_DOCS=true`).
- Frontend calls backend same-origin via `/api/v1/...` (no CORS needed in prod). Frontend internal route handlers live under `/api/health` only (all other `/api/*` is proxied to backend by Caddy; Next `rewrites` provides the same in `next dev`: `/api/v1/:path*` -> `BACKEND_INTERNAL_URL`). To avoid path collision, Caddy matches `/api/v1/*` and `/health` for backend; frontend owns `/api/health`.
- Expo mobile app uses `EXPO_PUBLIC_API_BASE_URL` (e.g. `https://campus.example.edu`) and bearer tokens.

## 2. Environment variables (source of truth for `.env.example`)

Format `NAME=default  # meaning`. Secrets have NO usable default in `.env.example` (`CHANGE_ME_...`); backend refuses to start in `ENV=production` if any secret still starts with `CHANGE_ME`.

General
- `ENV=development` # development|production
- `DOMAIN=localhost` # Caddy site address
- `GATEWAY_HTTP_PORT=8080`, `GATEWAY_HTTPS_PORT=8443` # dev host port mapping (prod override uses 80/443)
- `TZ=UTC` # all timestamps stored UTC (timestamptz); UI renders local
- `LOG_LEVEL=INFO`, `ENABLE_DOCS=false`
- `COLLEGE_NAME=Demo College`, `COLLEGE_LOGO_URL=` # optional branding, exposed via `GET /api/v1/config/public`; frontend reads `NEXT_PUBLIC_COLLEGE_NAME` fallback.

Database
- `POSTGRES_USER=campusface`, `POSTGRES_PASSWORD=CHANGE_ME_POSTGRES`, `POSTGRES_DB=campusface`, `POSTGRES_HOST=postgres`, `POSTGRES_PORT=5432`
- `DATABASE_URL=postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@${POSTGRES_HOST}:${POSTGRES_PORT}/${POSTGRES_DB}` (driver: psycopg 3, sync SQLAlchemy sessions; keep simple)
- `DB_POOL_SIZE=10`

Redis
- `REDIS_PASSWORD=CHANGE_ME_REDIS`, `REDIS_URL=redis://:${REDIS_PASSWORD}@redis:6379/0`

MinIO / storage
- `STORAGE_BACKEND=minio` # minio|local (local = disk fallback, used by unit tests and when MinIO unreachable at startup only if `STORAGE_FALLBACK_LOCAL=true`)
- `MINIO_ENDPOINT=minio:9000`, `MINIO_ACCESS_KEY=campusface`, `MINIO_SECRET_KEY=CHANGE_ME_MINIO`, `MINIO_BUCKET=campusface`, `MINIO_SECURE=false` # internal network plain HTTP; TLS terminates at Caddy
- `MINIO_ROOT_USER`/`MINIO_ROOT_PASSWORD` = same as access/secret key in compose.
- `LOCAL_STORAGE_DIR=/data/storage`

Auth / security
- `JWT_SECRET=CHANGE_ME_JWT` (>= 32 chars), `JWT_ALGORITHM=HS256`, `ACCESS_TOKEN_EXPIRE_MINUTES=60`, `COOKIE_SECURE=false` (true in prod), `COOKIE_NAME=cf_access`, `COOKIE_SAMESITE=lax`
- `SERVICE_TOKEN=CHANGE_ME_SERVICE_TOKEN` # static bearer for worker -> `/api/v1/internal/*`; compared with `hmac.compare_digest`
- `ADMIN_BOOTSTRAP_USERNAME=admin`, `ADMIN_BOOTSTRAP_PASSWORD=CHANGE_ME_ADMIN` # created on startup only if no users exist; `must_change_password=true`
- `CORS_ORIGINS=http://localhost:3000,http://localhost:8080` # comma list allowlist; `*` rejected in production
- `RATE_LIMIT_LOGIN=5/minute` # per IP+username
- `RATE_LIMIT_RECOGNIZE=30/minute` # per user
- `RATE_LIMIT_DEFAULT=300/minute` # per user/IP, all other endpoints
- `MAX_UPLOAD_MB=8`, `ALLOWED_IMAGE_TYPES=image/jpeg,image/png`
- `TRUSTED_PROXY_HOPS=1` # X-Forwarded-For hops for client IP

Recognition engine
- `RECOGNITION_ENGINE=opencv_sface` # compreface|opencv_sface (VPS prod: compreface)
- `MATCH_THRESHOLD=0.80` # normalized confidence >= -> identified
- `UNKNOWN_THRESHOLD=0.60` # normalized confidence < -> unknown; band [UNKNOWN, MATCH) -> needs_review. Invariant `0 < UNKNOWN <= MATCH <= 1`, checked at startup.
- `MIN_FACE_SIZE=80` # px, min(bbox w,h) in the source frame; smaller faces are skipped (worker) / rejected with `FACE_TOO_SMALL` (mobile recognize; mobile uses `MIN_FACE_SIZE_MOBILE=60`)
- `BLUR_THRESHOLD=60.0` # variance of Laplacian on grayscale face crop; below = too blurry
- `FRAME_SAMPLE_RATE=2` # frames/sec analysed per camera by the worker
- `TOP_K=3` # candidates returned by identify
- `DEDUP_WINDOW_SECONDS=30`
- `TRACK_RECOGNIZE_INTERVAL_SECONDS=10` # worker: re-send a still-visible track at most this often
- `TRACK_MAX_AGE_SECONDS=3`, `TRACK_IOU_THRESHOLD=0.3`
- `TRACK_QUALITY_WINDOW_FRAMES=5` # collect up to N frames of a new track, send the best-quality crop
- `SFACE_COSINE_ANCHOR=0.363` # native cosine mapping to confidence 0.80 (OpenCV-documented recommended threshold)
- `COMPREFACE_SIM_ANCHOR=0.80` # native similarity mapped to confidence 0.80 (identity by default)
- `SFACE_MODEL_PATH=/models/face_recognition_sface_2021dec.onnx`, `YUNET_MODEL_PATH=/models/face_detection_yunet_2023mar.onnx`, `YUNET_SCORE_THRESHOLD=0.8`
- `MODELS_DIR=/models` # fetched by `scripts/ops/fetch_models.sh` (infra-owned) or at image build; models are NOT committed to git
- `COMPREFACE_URL=http://compreface-api:8080`, `COMPREFACE_RECOGNITION_API_KEY=` , `COMPREFACE_DETECTION_API_KEY=` (optional), `COMPREFACE_TIMEOUT_SECONDS=10`, `COMPREFACE_DET_PROB_THRESHOLD=0.8`, `COMPREFACE_FACE_PLUGINS=` (empty)
- `COMPREFACE_VERSION=1.2.0`, `COMPREFACE_POSTGRES_PASSWORD=CHANGE_ME_CFDB`, `COMPREFACE_ADMIN_JAVA_OPTS=-Xmx1g`, `COMPREFACE_API_JAVA_OPTS=-Xmx2g` # fit 8 GB VPS

Worker
- `BACKEND_INTERNAL_URL=http://backend:8000`
- `WORKER_RQ_QUEUE=recognition`, `WORKER_CAMERA_REFRESH_SECONDS=30`, `WORKER_HEARTBEAT_SECONDS=15`
- `RTSP_TRANSPORT=tcp`, `RTSP_OPEN_TIMEOUT_MS=10000`, `RTSP_READ_TIMEOUT_MS=10000`, `RECONNECT_BACKOFF_MIN_SECONDS=1`, `RECONNECT_BACKOFF_MAX_SECONDS=60`
- `WORKER_MAX_CAMERAS=6` # warning above this on 4 vCPU; see risk doc

Retention (days; `0` = keep forever)
- `RETENTION_SNAPSHOTS_DAYS=30`, `RETENTION_RAW_EVENTS_DAYS=14`, `RETENTION_AUDIT_DAYS=365`, `RETENTION_SIGHTINGS_DAYS=180`, `RETENTION_RUN_HOUR_UTC=3`

Frontend / mobile
- `NEXT_PUBLIC_API_BASE_URL=` (empty = same origin), `BACKEND_INTERNAL_URL` (server side), `NEXT_PUBLIC_COLLEGE_NAME`
- `EXPO_PUBLIC_API_BASE_URL=http://localhost:8080`

Backups (infra)
- `BACKUP_DIR=/var/backups/campusface`, `BACKUP_KEEP_DAYS=14`, `BACKUP_ENCRYPT_PASSPHRASE=` (optional; gpg symmetric)

## 3. Confidence normalization

Every engine returns `confidence` in [0,1]. Thresholds are engine-agnostic. Shared helper in `app/recognition/base.py`:

```python
CONF_ANCHOR = 0.80   # fixed constant, NOT MATCH_THRESHOLD (changing MATCH_THRESHOLD must not recalibrate)
def calibrate(native: float, anchor: float) -> float:
    """Piecewise linear: 0->0, anchor->0.80, 1->1; clamped to [0,1]."""
    if native <= 0: return 0.0
    if native >= 1: return 1.0
    if native < anchor: return CONF_ANCHOR * native / anchor
    return CONF_ANCHOR + (1 - CONF_ANCHOR) * (native - anchor) / (1 - anchor)
```
- `compreface`: native = `similarity` from the recognize API (0..1). anchor = `COMPREFACE_SIM_ANCHOR` (default 0.80 => identity map). Operators tune this per deployment after measuring on their campus data.
- `opencv_sface`: native = cosine similarity of 128-d SFace embeddings (L2-normalized, `FaceRecognizerSF.match(..., FR_COSINE)` equals dot product). anchor = `SFACE_COSINE_ANCHOR` = 0.363 (OpenCV's recommended cosine threshold), so cosine 0.363 -> 0.80, cosine 0.272 -> 0.60 (default UNKNOWN), cosine 0.5 -> ~0.87. Note: with the default anchors, MATCH 0.80 is the vendor-recommended operating point; raise MATCH_THRESHOLD (0.85-0.9) for stricter deployments.
- Stored values: `sightings.confidence` = normalized; `recognition_events_raw.payload` holds native score too (`native_score`).
- Per-engine override: `MATCH_THRESHOLD_<ENGINE>` / `UNKNOWN_THRESHOLD_<ENGINE>` (e.g. `MATCH_THRESHOLD_SFACE`, `MATCH_THRESHOLD_COMPREFACE`) optional; if set, override the global for that engine. Resolved by `Settings.thresholds_for(engine_name) -> (match, unknown)`.

## 4. Decision rule (`app/services/decision.py`)

```python
@dataclass
class Decision:
    status: Literal["identified","needs_review","unknown"]
    person_id: UUID | None   # set for identified AND needs_review (best candidate); None for unknown
    confidence: float        # best candidate's normalized confidence (0.0 if none)
    candidate_person_ids: list[...]  # top_k for review UI
def decide(candidates, match_threshold, unknown_threshold) -> Decision
```
- no candidate -> `unknown`, person_id None, confidence 0.
- c >= MATCH -> `identified`.
- UNKNOWN <= c < MATCH -> `needs_review`, person_id = best candidate (provisional).
- c < UNKNOWN -> `unknown`, person_id None (best candidate kept only in `bbox_json.top_candidates` for audit, not as person_id).
- Only persons with `status='active'` are matchable. If top candidate maps to an inactive/deleted person, drop it and re-evaluate.
- Sighting statuses: `identified`, `needs_review`, `unknown`, `confirmed`, `rejected`.
- Review actions (`POST /api/v1/review/{sighting_id}/{action}`): `confirm` (needs_review -> `confirmed`, person_id kept), `reassign` (body `person_id`; -> `confirmed` with new person_id), `reject` (-> `rejected`, person_id set NULL, original kept in `bbox_json.review.previous_person_id`). Unknown sightings can also be `reassign`ed (identify manually) or `reject`ed (dismiss). Every action writes `audit_logs` (`review.confirm` etc.) and sets `reviewed_by`, `reviewed_at`, optional `review_note`.
- Unknown handling: face crop stored; no biometric template stored for unknowns; no auto-enrolment, ever.

## 5. Dedup rule (`app/services/dedup.py`)

Key for known/provisional persons: `(person_id, camera_id)`; for unknowns: `(camera_id, track_id)` (worker) - mobile unknowns never dedup (each upload is an explicit user action; `track_id` null).
- Within `DEDUP_WINDOW_SECONDS` of the existing sighting's `last_seen_at`: UPDATE the existing sighting: `last_seen_at = new ts`, `hit_count += 1`, and if new confidence is higher, replace `confidence`, `snapshot_path`, `bbox_json` (keep best). No new row. Return `deduplicated=true` + existing sighting id.
- Redis keys: `dedup:p:{person_id}:{camera_id}` -> sighting_id, TTL = window; `dedup:t:{camera_id}:{track_id}` -> sighting_id, TTL = window. Set with `SET key val EX window`.
- DB fallback if Redis is down or key missing: `SELECT ... FROM sightings WHERE person_id=:p AND camera_id=:c AND last_seen_at >= :ts - window ORDER BY last_seen_at DESC LIMIT 1 FOR UPDATE`. Race-safety: sightings dedup inside a transaction using a Postgres advisory lock `pg_advisory_xact_lock(hashtext(person_id||camera_id))`.
- Window is measured against the frame timestamp (`frame_ts`) supplied by the worker, not server receive time, clamped to `now`.
- Key stays `(person_id, camera_id)` regardless of status. When merging a hit into an existing sighting, status is upgraded to the higher rank (`identified` > `needs_review`); a sighting already `confirmed`/`rejected` by a human is never merged into (a new sighting is inserted).
- `recognition_events_raw` is written for every recognition attempt (including deduped) - it is the audit trail.

## 6. Engine interface (`app/recognition/base.py`)

```python
@dataclass(frozen=True)
class BBox: x: int; y: int; w: int; h: int
@dataclass
class DetectedFace: bbox: BBox; score: float; landmarks: list[tuple[float,float]] | None  # 5 points
@dataclass
class Candidate: subject_key: str; confidence: float; native_score: float; bbox: BBox | None
class EngineError(Exception): ...
class NoFaceError(EngineError): ...
class MultipleFacesError(EngineError): ...   # enroll_face requires exactly one face (largest accepted if enroll_allow_multiple=False -> raises)

class RecognitionEngine(ABC):
    name: str   # 'compreface' | 'opencv_sface'
    @abstractmethod
    def enroll_face(self, subject_key: str, image_bytes: bytes) -> str: ...   # returns engine_face_id (str). Raises NoFaceError / MultipleFacesError.
    @abstractmethod
    def delete_face(self, engine_face_id: str) -> None: ...                   # idempotent
    @abstractmethod
    def delete_subject(self, subject_key: str) -> None: ...                   # idempotent; removes all faces
    @abstractmethod
    def identify(self, image_bytes: bytes, top_k: int = 3) -> list[tuple[DetectedFace, list[Candidate]]]: ...
        # one entry per detected face in the image (largest first); candidates sorted desc by normalized confidence; [] candidates => no match
    @abstractmethod
    def detect(self, image_bytes: bytes) -> list[DetectedFace]: ...
    @abstractmethod
    def health(self) -> dict: ...   # {"ok": bool, "engine": name, "detail": str}
def get_engine(settings) -> RecognitionEngine   # cached singleton; in app/recognition/__init__.py or factory.py
```
- `subject_key` = `persons.person_code` (string, unique). For CompreFace it is the CompreFace subject name; do NOT put names/PII in it.
- `engine_face_id`: CompreFace `image_id` (uuid string); for opencv_sface the `face_embeddings.id` (uuid string).
- `identify` input is a full image or a pre-cropped face; engines must handle both (SFace: YuNet detect on the input; if no face found and image is small/square (<= 256 px side after crop-with-margin from worker), fall back to treating the whole image as an aligned-ish face by padding and re-detecting once; else return []).
- File layout: `app/recognition/{__init__,base,factory,compreface_engine,sface_engine,sface_index,quality}.py`.
- `sface_engine`: uses `cv2.FaceDetectorYN` + `cv2.FaceRecognizerSF` (`alignCrop` + `feature`). Embeddings stored in `face_embeddings` (float32 bytes, 128 dims). `sface_index`: in-memory numpy matrix (N x 128, L2-normalized) + parallel arrays of person_code/face_id; loaded at first use; reloaded when Redis key `faceindex:version` (INCR on every enroll/delete) changes (checked at most once per second). Search = matrix @ query, per-subject max, top_k. Multi-process safe via version key.
- `compreface_engine`: HTTP via `httpx`. Enroll: `POST {URL}/api/v1/recognition/faces?subject={key}&det_prob_threshold=...` (x-api-key header, multipart `file`) -> `image_id`. Recognize: `POST {URL}/api/v1/recognition/recognize?limit=1&prediction_count={top_k}&det_prob_threshold=...` -> `result[].box{x_min,y_min,x_max,y_max}`, `result[].subjects[{subject,similarity}]`. Delete face: `DELETE /api/v1/recognition/faces/{image_id}`. Delete subject: `DELETE /api/v1/recognition/subjects/{subject}`. Create subject: `POST /api/v1/recognition/subjects {"subject":...}` (ignore 'already exists'). Retries: 2 with backoff on 5xx/timeouts.
- `quality.py`: `blur_score(img_bgr_crop)`, `face_size_ok`, shared by backend (mobile) and mirrored in worker (the worker must not import backend; duplicate small functions, keep identical semantics).

## 7. Storage interface (`app/services/storage.py`)

```python
class Storage(Protocol):
    def put(self, key: str, data: bytes, content_type: str = "image/jpeg") -> str: ...   # returns key
    def get(self, key: str) -> bytes: ...
    def stream(self, key: str) -> Iterator[bytes]: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...                   # idempotent
    def delete_prefix(self, prefix: str) -> int: ...
    def list_older_than(self, prefix: str, cutoff: datetime) -> Iterator[str]: ...
def get_storage(settings) -> Storage    # MinioStorage (boto3 or minio-py) or LocalStorage (LOCAL_STORAGE_DIR)
```
Key layout (single bucket `MINIO_BUCKET`, private):
- `enrollment/{person_id}/{image_id}.jpg` - original enrollment image (encrypted at rest: MinIO SSE optional; document disk encryption in deployment guide).
- `snapshots/{yyyy}/{mm}/{dd}/{sighting_id}.jpg` - face crop (JPEG q85) stored per sighting (best crop).
- `frames/{yyyy}/{mm}/{dd}/{sighting_id}.jpg` - optional full frame with bbox (worker may send `frame` part; default off `STORE_FULL_FRAME=false`).
- `raw/{yyyy}/{mm}/{dd}/{event_id}.jpg` - raw event crop (only if `STORE_RAW_IMAGES=true`, default false).
`snapshot_path` in DB stores the key, never a URL. Only `GET /api/v1/snapshots/{sighting_id}` and `GET /api/v1/persons/{id}/images/{image_id}/file` serve bytes, after RBAC check, with `Cache-Control: private, no-store`.

## 8. Roles (RBAC)

`admin` > `operator` > `viewer`.
- viewer: read persons, sightings, timeline, stats, cameras, snapshots.
- operator: viewer + enrollment (create/edit persons, upload images), review actions, camera create/edit/disable, mobile recognize, test recognize.
- admin: operator + users CRUD, delete person (erasure), delete camera, audit log read, retention run, engine reindex, settings.
`require_role("admin"|"operator"|"viewer")` dependency in `app/core/deps.py` (inclusive: operator passes viewer checks). Service token principal ("worker") is only valid on `/api/v1/internal/*`.

## 9. REST API summary (prefix `/api/v1`; full shapes in `api-spec.md`)

All JSON UTF-8; timestamps ISO-8601 UTC with `Z`; ids UUID strings; pagination `?limit=50&offset=0` -> `{"items":[...],"total":N,"limit":50,"offset":0}`; errors `{"error":{"code":"STRING_CODE","message":"...","details":{}}}` with proper HTTP status. Request id header `X-Request-ID` echoed and logged.

| Area | Endpoints (role) |
|---|---|
| auth | `POST /auth/login` (public, rate-limited) -> `{access_token, token_type, expires_in, user}` + httpOnly cookie; `POST /auth/logout` (any); `GET /auth/me` (any); `POST /auth/change-password` (any) |
| users | `GET/POST /users`, `GET/PATCH/DELETE /users/{id}` (admin) |
| persons | `GET /persons` (viewer; q, role, department, status, limit/offset; includes `image_count`, `last_seen`), `POST /persons` (operator), `GET /persons/{id}` (viewer), `PATCH /persons/{id}` (operator), `DELETE /persons/{id}` (admin, erasure), `GET /persons/{id}/images` (viewer), `GET /persons/{id}/images/{image_id}/file` (viewer), `DELETE /persons/{id}/images/{image_id}` (operator), `GET /persons/{id}/timeline` (viewer; from,to,camera_id), `GET /persons/{id}/last-seen` (viewer) |
| enrollment | `POST /persons/{id}/images` (operator; multipart `files[]` 1..5 per request, max 5 stored per person -> 409 `IMAGE_LIMIT`), `POST /enrollment/bulk` (admin; JSON `{"root_path":"/enrollment"}` server-side import, or multipart zip `archive`), `POST /enrollment/reindex` (admin) |
| cameras | `GET/POST /cameras`, `GET/PATCH/DELETE /cameras/{id}`, `GET /cameras/status` (viewer for GET, operator create/patch, admin delete) |
| recognize | `POST /recognize` (operator; multipart `image`, `camera_id` or `location`, `source=mobile_camera`) |
| sightings | `GET /sightings` (viewer; filters), `GET /sightings/{id}` (viewer), `GET /sightings/live` (viewer, `?since=ISO` poll; SSE `GET /sightings/stream` optional - STUB-free polling is the contract, frontend polls every 3 s) |
| review | `GET /review` (operator; needs_review + unknown, `status`, camera, date), `POST /review/{sighting_id}/confirm|reassign|reject` (operator) |
| snapshots | `GET /snapshots/{sighting_id}` (viewer) |
| stats | `GET /stats/overview` (viewer) |
| audit | `GET /audit` (admin; filters actor, action, target_type, date) |
| internal (service token) | `GET /internal/cameras`, `POST /internal/recognize-crop`, `POST /internal/cameras/{id}/heartbeat` |
| ops | `GET /health` (public; DB, Redis, storage, engine), `GET /metrics` (Prometheus; internal network only, optionally `METRICS_TOKEN`), `GET /config/public` (public: college name/logo, thresholds read-only) |

Mobile recognize payload (response `200`):
```json
{"sighting_id":"uuid","status":"identified|needs_review|unknown","display":"Identified|Unknown / Needs review|Unknown","confidence":0.91,"person":{"id":"uuid","person_code":"S1001","name":"...","role":"student","department":"CS"}|null,"candidates":[{"person_id":"uuid","name":"...","confidence":0.71}],"bbox":{"x":..,"y":..,"w":..,"h":..},"camera_id":"uuid|null","location":"Library","source":"mobile_camera","deduplicated":false,"seen_at":"..."}
```
No face -> `422 {"error":{"code":"NO_FACE_DETECTED"}}`; too small/blurry -> `422 FACE_TOO_SMALL|FACE_TOO_BLURRY`; multiple faces -> each face processed, response `{"results":[...]}` is NOT used: contract = largest face only plus `faces_detected: N` field. (Keeps mobile UI trivial.)

Internal crop payload (`POST /internal/recognize-crop`, multipart): parts `crop` (jpeg), `meta` (JSON string): `{"camera_id":"uuid","track_id":"cam-uuid:1234","bbox":{"x","y","w","h"},"frame_ts":"ISO","frame_size":[w,h],"quality":{"blur":123.4,"face_size":112,"det_score":0.93},"source":"cctv_rtsp"}`. Response: same shape as mobile result.

## 10. Backend module layout (apps/backend; ownership in brackets)

```
apps/backend/
  pyproject.toml Dockerfile alembic.ini           [bootstrap]
  alembic/env.py alembic/versions/0001_initial.py [bootstrap]
  app/main.py                                     [bootstrap] app factory, router include, middleware, lifespan (bootstrap admin, engine warmup)
  app/core/config.py db.py deps.py                [bootstrap] Settings(pydantic-settings), engine/session, get_db, get_current_user, require_role, get_service_principal
  app/core/security.py ratelimit.py logging.py metrics.py   [backend-auth]
  app/models/{__init__,user,person,person_image,camera,sighting,raw_event,audit_log,face_embedding}.py  [bootstrap]
  app/schemas/common.py [bootstrap]; persons.py cameras.py [people]; recognition.py sightings.py [recognition]
  app/api/auth.py users.py audit.py               [backend-auth]
  app/api/recognize.py sightings.py review.py internal.py snapshots.py [recognition]
  app/api/persons.py enrollment.py cameras.py stats.py [people]
  app/recognition/*                               [recognition]
  app/services/audit.py retention.py              [backend-auth]
  app/services/decision.py dedup.py storage.py sightings.py recognize.py [recognition]
  app/services/persons.py enrollment.py cameras.py stats.py [people]
  app/jobs/retention.py                           [backend-auth]
  app/cli/                                        [backend-auth] `python -m app.cli create-user|reset-password|run-retention|erase-person`
  scripts/bulk_enroll.py                          [people]
  tests/ conftest.py [bootstrap]; test_*.py per ownership; tests/integration/ [demo]
```
Contracts between modules (callable signatures):
- `app.services.audit.log_action(db, *, actor: Principal|None, action: str, target_type: str|None, target_id: str|None, details: dict|None, request: Request|None) -> None` (never stores image bytes or embeddings in `details`). Action names: `auth.login`, `auth.login_failed`, `auth.logout`, `user.create|update|delete`, `person.create|update|delete|erase`, `person.image.add|delete`, `enrollment.bulk`, `camera.create|update|delete`, `recognize.mobile`, `review.confirm|reassign|reject`, `person.view_timeline`, `audit.view`, `retention.run`, `engine.reindex`.
- `app.services.sightings.record_recognition(db, *, engine_result, camera, source, track_id, frame_ts, crop_bytes, bbox, quality) -> SightingResult` is the SINGLE write path for sightings, used by `/recognize` and `/internal/recognize-crop` (decision + dedup + storage + raw event).
- `app.services.persons.erase_person(db, person_id, actor)` (people module): calls engine `delete_subject`, deletes `face_embeddings`, enrollment images, snapshot objects (storage `delete`), and DELETES the person's sightings and raw events explicitly (no DB cascade reliance), then the person row. Audit entry `person.erase` retains only `person_code` and counts.
- `Principal` dataclass in `app/core/deps.py`: `id, username, role, is_service`.

## 11. Worker design (`apps/worker`)

Package `worker/` (separate pyproject; does NOT import backend). Python 3.12, `opencv-python-headless`, `numpy`, `httpx`, `redis`, `rq`, `structlog`, `prometheus-client`.
```
apps/worker/{pyproject.toml,Dockerfile,README.md}
  worker/{__init__,main,config,supervisor,capture,detector,quality,tracker,pipeline,jobs,backend_client,heartbeat,healthcheck,metrics,logging}.py
  tests/
```
- `supervisor`: every `WORKER_CAMERA_REFRESH_SECONDS` call `GET /internal/cameras` (active only: `[{"id","name","location","rtsp_url","active","config":{...}}]`); start thread per new camera, stop thread for removed/inactive, restart on `rtsp_url` change. Warn if > `WORKER_MAX_CAMERAS`.
- `capture`: `cv2.VideoCapture(url, cv2.CAP_FFMPEG)` with env `OPENCV_FFMPEG_CAPTURE_OPTIONS="rtsp_transport;tcp|timeout;10000000"` (set before open). `rtsp_url` may be an `rtsp://`, `http(s)://` MJPEG, or a filesystem path / `file://` (mock video; loops at EOF when `loop=true` default for files; honors native fps by sleeping so the file plays in real time). Reconnect with exponential backoff (min..max, jitter), status transitions `connecting|online|offline|error` reported via heartbeat. Grab-skipping: read continuously (`grab()`) to avoid buffer lag, `retrieve()` only at sample interval `1/FRAME_SAMPLE_RATE`.
- `detector`: YuNet (`cv2.FaceDetectorYN`), input size set per frame, returns bbox + 5 landmarks + score.
- `quality`: reject if `min(w,h) < MIN_FACE_SIZE`; Laplacian variance of the grayscale crop (resized to 112x112 for scale invariance) `< BLUR_THRESHOLD`; frontalness: yaw proxy = |(nose_x - eye_mid_x)| / inter-ocular distance > 0.45 reject; quality score = det_score * min(1, size/160) * min(1, blur/(2*BLUR_THRESHOLD)) * (1 - yaw_proxy).
- `tracker`: simple IoU tracker (greedy IoU match, `TRACK_IOU_THRESHOLD`, expire after `TRACK_MAX_AGE_SECONDS`), track id `"{camera_id}:{n}"`. A new track buffers up to `TRACK_QUALITY_WINDOW_FRAMES` quality-passing detections, then sends the best crop (or sends sooner if track ends). A track still alive is re-sent only every `TRACK_RECOGNIZE_INTERVAL_SECONDS` with the best crop since last send. Tracks with zero quality-passing frames send nothing.
- `pipeline`: per-frame glue; on send, crop with 25% margin, JPEG q85, enqueue RQ job `worker.jobs.recognize_crop(camera_id, track_id, bbox, frame_ts_iso, quality, crop_jpeg_bytes)` onto queue `WORKER_RQ_QUEUE` (Redis, bytes pickled; crop <= ~60 KB). Backpressure: if queue length > 200, drop and count `worker_crops_dropped_total`.
- `jobs.recognize_crop`: `POST {BACKEND_INTERNAL_URL}/api/v1/internal/recognize-crop` with `Authorization: Bearer $SERVICE_TOKEN`; 3 retries on 5xx/timeouts; 4xx not retried.
- `heartbeat`: every `WORKER_HEARTBEAT_SECONDS` per camera `POST /internal/cameras/{id}/heartbeat {"status","fps","last_frame_at","frames_processed","faces_detected","error"}`; also touches `/tmp/worker.alive` for the healthcheck.
- Metrics: worker exposes Prometheus on `:9100` (internal): `worker_frames_total{camera}`, `worker_faces_total`, `worker_crops_sent_total`, `worker_crops_dropped_total`, `worker_camera_up{camera}`.
- Process model: container `cf-worker` runs `python -m worker.main` (supervisor + capture threads, enqueues); container `cf-rq-worker` runs `rq worker -u $REDIS_URL recognition` using the `worker` package (jobs module importable). Both share one image.

## 12. Logging and metrics

- structlog JSON to stdout: keys `ts, level, event, service, request_id, user_id, ...`. Never log image bytes, tokens, passwords, embeddings.
- Backend `/metrics` (prometheus_client): `http_requests_total{method,path,status}`, `http_request_duration_seconds`, `recognitions_total{status,source,engine}`, `recognition_latency_seconds{engine}`, `sightings_deduplicated_total`, `review_queue_size`, `login_failures_total`, `engine_up`.

## 13. Frontend (apps/frontend) required routes

`/login`, `/` overview, `/live` (live sightings), `/persons` (list + search), `/persons/new`, `/persons/[id]` (profile, images, last-seen, timeline), `/enrollment` (bulk upload/import), `/cameras` (CRUD + status), `/review` (needs_review/unknown queue), `/sightings` (filters), `/audit` (admin), `/users` (admin), `/capture` (PWA mobile-web capture fallback: getUserMedia / `<input capture>`, camera/location select, result card), `/api/health`. Next.js App Router, TypeScript, Tailwind; auth via httpOnly cookie set by backend login; fetch with `credentials: 'include'`.

## 14. Mobile (apps/mobile)

Expo (latest SDK, TS): login screen, location/camera picker (`GET /cameras`), `expo-camera` capture, upload to `POST /recognize` as multipart with bearer token (stored via `expo-secure-store`), result screen showing status label (`Identified`/`Unknown / Needs review`), name, confidence %. `EXPO_PUBLIC_API_BASE_URL` configurable.

## 15. Seed/demo (demo agent)

`scripts/seed.py` creates admin/operator/viewer demo users (env-guarded `ALLOW_DEMO_SEED=true`), 2 cameras (`Main Gate` -> `file:///data/mock-videos/gate.mp4` or rtsp://mediamtx:8554/gate, `Library`), and enrolls persons from `data/enrollment/{students,teachers}/<code>_<name>/*.jpg`. Folder name parse: `<person_code>_<Full_Name>` split on first underscore; underscores in the remainder -> spaces. Demo images are user-provided or synthetically fetched; never commit real faces.

## 16. Bulk import rules (`scripts/bulk_enroll.py`, `/enrollment/bulk`)

Root `/enrollment/students/<student_id_name>/*.jpg|jpeg|png`, `/enrollment/teachers/<teacher_id_name>/...`. Idempotent: person upsert by `person_code`; image dedup by SHA-256 (`person_images.sha256` unique per person) -> skipped as `duplicate`; > 5 images per person -> first 5 by filename, rest `skipped_limit`. Per-image failure (no face / multiple faces) is recorded, does not abort the batch. Report JSON: `{"persons_created":n,"persons_existing":n,"images_enrolled":n,"images_duplicate":n,"images_failed":[{"path","reason"}]}`. Faces that already match a *different* enrolled person with confidence >= MATCH_THRESHOLD are flagged `possible_duplicate_identity` in the report (still enrolled unless `--strict`).
