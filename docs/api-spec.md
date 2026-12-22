# api-spec.md - REST API (prefix `/api/v1`)

Authoritative summary lives in `contracts.md` section 9; this file gives request/response shapes. FastAPI generates OpenAPI at `/openapi.json` (`/docs` when enabled); Pydantic models must match these shapes.

Conventions: JSON; ids UUID; timestamps ISO-8601 UTC (`2026-01-05T09:30:00Z`); auth via `Authorization: Bearer <jwt>` or httpOnly cookie `cf_access` (cookie-authenticated mutating requests must send header `X-Requested-With: campusface` as CSRF guard; SameSite=Lax). Pagination `limit` (1-200, default 50), `offset`. Error body: `{"error":{"code","message","details"}}`. Codes: `UNAUTHENTICATED`(401), `FORBIDDEN`(403), `NOT_FOUND`(404), `CONFLICT`/`DUPLICATE_PERSON_CODE`/`IMAGE_LIMIT`(409), `VALIDATION_ERROR`(422), `NO_FACE_DETECTED`/`MULTIPLE_FACES`/`FACE_TOO_SMALL`/`FACE_TOO_BLURRY`(422), `PAYLOAD_TOO_LARGE`(413), `UNSUPPORTED_MEDIA_TYPE`(415), `RATE_LIMITED`(429, `Retry-After`), `ENGINE_UNAVAILABLE`(503).

## Auth
- `POST /auth/login` public, rate limited. Body `{"username","password"}`. 200 `{"access_token","token_type":"bearer","expires_in":3600,"user":{"id","username","role","full_name","must_change_password"}}` + `Set-Cookie`. 401 `UNAUTHENTICATED` (generic message). Audit `auth.login` / `auth.login_failed`.
- `POST /auth/logout` -> 204, clears cookie.
- `GET /auth/me` -> user object.
- `POST /auth/change-password` `{"current_password","new_password"(min 10)}` -> 204.

## Users (admin)
- `GET /users` -> page of `{id,username,email,full_name,role,is_active,last_login_at,created_at}`.
- `POST /users` `{"username","password","role","email?","full_name?"}` -> 201 user.
- `PATCH /users/{id}` `{"role?","is_active?","full_name?","email?","password?"}`; `DELETE /users/{id}` -> 204 (cannot delete self or last admin).

## Persons
Person: `{"id","person_code","name","role":"student|teacher","department","email","status","consent_recorded_at","consent_reference","image_count":2,"last_seen":{"seen_at","camera_id","camera_name","location","sighting_id","status"}|null,"created_at","updated_at"}`.
- `GET /persons?q=&role=&department=&status=&limit=&offset=` (viewer) -> page. `q` matches name or person_code (case-insensitive substring).
- `POST /persons` (operator) `{"person_code","name","role","department?","email?","consent_recorded_at?","consent_reference?"}` -> 201; duplicate code -> 409 `DUPLICATE_PERSON_CODE` with `details.existing_id`.
- `GET /persons/{id}`; `PATCH /persons/{id}` (operator; fields above + `status`; setting inactive keeps embeddings but excludes from matching).
- `DELETE /persons/{id}` (admin) -> 200 `{"erased":true,"images":n,"embeddings":n,"snapshots":n,"sightings":n}` (right to erasure; see risk doc).
- `GET /persons/{id}/images` -> `[{"id","original_filename","width","height","status","engine","created_at","url":"/api/v1/persons/{id}/images/{image_id}/file"}]`.
- `GET /persons/{id}/images/{image_id}/file` -> image bytes (auth-checked).
- `DELETE /persons/{id}/images/{image_id}` (operator) -> 204 (also deletes engine face/embedding).
- `GET /persons/{id}/timeline?from=&to=&camera_id=&limit=&offset=` (viewer) -> `{"person":{...},"items":[{"sighting_id","camera_id","camera_name","location","seen_at","last_seen_at","hit_count","confidence","status","source","snapshot_url":"/api/v1/snapshots/{id}"}],"total"}` ordered `seen_at` desc; only statuses identified/confirmed (needs_review shown with flag when `include_review=true`).
- `GET /persons/{id}/last-seen` -> `{"person_id","last_seen":{...}|null}`.

## Enrollment
- `POST /persons/{id}/images` (operator) multipart `files` (1-5 JPEG/PNG, <= `MAX_UPLOAD_MB` each). Per-file result, 200 (207-style in body): `{"results":[{"filename","status":"enrolled|duplicate|failed","image_id?","reason?":"NO_FACE_DETECTED|MULTIPLE_FACES|FACE_TOO_SMALL|ENGINE_UNAVAILABLE|POSSIBLE_DUPLICATE_IDENTITY","possible_duplicate_identity?":{"person_id","person_code","confidence"}}],"image_count":3}`. Exceeding 5 total -> 409 `IMAGE_LIMIT`. Same bytes again -> `duplicate` (graceful, not error). A face that already matches a DIFFERENT enrolled person at >= MATCH_THRESHOLD is refused (`failed`, `POSSIBLE_DUPLICATE_IDENTITY`, with `possible_duplicate_identity`) unless the query flag `?force=true` is sent (then enrolled and still flagged). `GET /persons/{id}/images/{iid}/file` (viewer) is audited as `person.image.view`.
- `POST /enrollment/bulk` (admin): JSON `{"root_path":"/enrollment","strict":false}` (server path, must be under `ENROLLMENT_ROOT` allowlist, default `/enrollment`) or multipart `archive` (zip with the `students/`,`teachers/` layout). Returns report per contracts.md section 16. Runs synchronously for <= 100 images else returns 202 `{"job_id"}` (RQ) with `GET /enrollment/bulk/{job_id}` status. (MVP: synchronous only; async is allowed to be omitted but if omitted the endpoint caps at 200 images -> 413.)
- `POST /enrollment/reindex` (admin): re-embeds all `person_images` from storage with current engine (needed after changing engine/model). -> `{"reindexed":n,"failed":n}`.

## Cameras
Camera: `{"id","camera_code","name","location","rtsp_url"(masked unless admin),"kind","zone","unknown_policy","active","status","last_heartbeat_at","last_frame_at","last_error","fps","config":{}}`.
- `GET /cameras?active=&kind=&zone=` (viewer); `GET /cameras/status` -> `[{id,name,location,status,last_heartbeat_at,fps,sightings_last_hour}]`.
- `POST /cameras` (operator) `{"camera_code","name","location","rtsp_url?","kind?","active?","config?"}` -> 201 (validates scheme rtsp/rtsps/file/http(s) or absolute path; `file` paths must be under `MOCK_VIDEO_ROOT` default `/data/mock-videos`).
- `zone` is one of gate|entrance|corridor|classroom|common|perimeter|other (default other). `unknown_policy` is `store` (default) or `discard`: for `discard` cameras unknown/needs_review faces are not stored at all (no sighting/snapshot/raw event); recognize endpoints return `{"status":"discarded","discarded":true,"sighting_id":null}` and `faces_discarded_total{camera_id}` is incremented. Changing zone/unknown_policy requires admin and is audited as `camera.policy_change`.
- `PATCH /cameras/{id}` (operator; zone/unknown_policy admin only); `DELETE /cameras/{id}` (admin; sightings keep `location_text`, `camera_id` set NULL).

## Recognize (mobile / manual)
`POST /recognize` (operator; rate limit `RATE_LIMIT_RECOGNIZE`) multipart: `image` (jpeg/png), `camera_id?` (uuid) or `location?` (string <= 200; one required), `source` (default and only allowed `mobile_camera`). Response 200 per contracts.md section 9 (largest face; `faces_detected`). A sighting is always created/merged (unknowns included, `status=unknown`, shown "Unknown"; `needs_review` shown "Unknown / Needs review"). Audit `recognize.mobile`.

## Sightings
Sighting: `{"id","person":{id,person_code,name,role,department}|null,"camera_id","camera_name","location","source","status","seen_at","last_seen_at","hit_count","confidence","engine","snapshot_url","track_id","reviewed_by","reviewed_at","review_note","bbox"}`.
- `GET /sightings?person_id=&role=&camera_id=&source=&status=&from=&to=&min_confidence=&max_confidence=&q=&sort=seen_at:desc&limit=&offset=` (viewer; `status` accepts comma list).
- `GET /sightings/{id}`.
- `GET /sightings/live?since=<ISO>&limit=50` -> `{"items":[...newest first...],"server_time":"..."}` polling endpoint (UI polls every 3 s passing last `server_time`; returns sightings with `last_seen_at > since`, so dedup updates also surface).

## Review
- `GET /review?status=needs_review,unknown&camera_id=&from=&to=&limit=&offset=` (operator) -> page of sightings plus `candidates:[{person_id,person_code,name,confidence,image_url?}]` derived from `bbox.top_candidates`.
- `POST /review/{sighting_id}/confirm` body `{"note?"}` (needs_review only) -> sighting `confirmed`.
- `POST /review/{sighting_id}/reassign` body `{"person_id","note?"}` -> `confirmed` with person.
- `POST /review/{sighting_id}/reject` body `{"note?"}` -> `rejected`.
409 if already reviewed. All audit-logged.

## Snapshots
`GET /snapshots/{sighting_id}` (viewer) -> `image/jpeg`, `Cache-Control: private, no-store`; 404 if purged by retention. Snapshot views are audited as `snapshot.view` (same actor + same sighting within 60 s collapse into one entry) and counted in a Prometheus metric. Person timeline views and review actions are audited.

## Stats
`GET /stats/overview` -> `{"persons":{"total","students","teachers","active"},"cameras":{"total","online","offline"},"sightings":{"today","last_hour","identified_today","unknown_today"},"review_queue":n,"top_cameras":[{camera_id,name,count}],"hourly":[{"hour","count"}](last 24h),"engine":{"name","ok"}}`.

## Audit (admin)
`GET /audit?actor=&action=&target_type=&target_id=&from=&to=&limit=&offset=` -> page of `{id,ts,actor_username,actor_role,action,target_type,target_id,details,ip,request_id}`.

## Internal (service token; not exposed by Caddy)
- `GET /internal/cameras` -> `{"cameras":[{"id","camera_code","name","location","rtsp_url","active","config"}]}` (active only, unmasked URL).
- `POST /internal/recognize-crop` multipart `crop`, `meta` (see contracts.md). -> decision payload. 200 also for dedup (`deduplicated:true`). 422 for undecodable crop.
- `POST /internal/cameras/{id}/heartbeat` body `{"status","fps","last_frame_at","frames_processed","faces_detected","error"}` -> 204.

## Ops
- `GET /health` -> `{"status":"ok|degraded","checks":{"db":"ok","redis":"ok","storage":"ok","engine":{"name","ok"}},"version":"x.y.z"}`; 200 when db ok (even if engine degraded -> `degraded`), 503 if db down.
- `GET /metrics` Prometheus text.
- `GET /config/public` -> `{"college_name","logo_url","match_threshold","unknown_threshold","engine"}`.

## README curl examples (required by README owner)
```
TOKEN=$(curl -sX POST $BASE/api/v1/auth/login -H 'content-type: application/json' -d '{"username":"admin","password":"..."}' | jq -r .access_token)
curl -H "Authorization: Bearer $TOKEN" "$BASE/api/v1/persons?q=asha"
curl -H "Authorization: Bearer $TOKEN" -F image=@face.jpg -F location="Library" -F source=mobile_camera $BASE/api/v1/recognize
```

## Round-1 QA additions
- Error `403 PASSWORD_CHANGE_REQUIRED`: any endpoint except `GET /auth/me` and `POST /auth/change-password` while the user's `must_change_password` is true (disable with `ENFORCE_PASSWORD_CHANGE=false`).
- `POST /users` accepts optional `must_change_password` (default true); `PATCH /users/{id}` with a `password` sets it true unless `must_change_password` is given. Passwords: 10+ chars, not common, two character classes (422 otherwise). A password change/reset revokes older tokens (401).
- `POST /recognize` -> `503 GALLERY_NOT_READY` when the engine gallery is empty/not loaded while enrolled images exist (no unknown sighting is written). When nobody is enrolled, the sighting is tagged `quality.reason = "gallery_empty"`.
- `POST /recognize` with a `camera_id` of a `cctv` camera keeps that camera's location but stores `camera_id = null` (source stays `mobile_camera`).
- Review: `needs_review` -> confirm | reassign | reject; `unknown` -> reassign | reject (confirm returns 409). The optional `note` is stored in `review_note` and in the audit details.
- `DELETE /persons/{id}` also scrubs the person from `top_candidates` / raw-event `candidates` of other rows; `embeddings` counts the stored face vectors.
