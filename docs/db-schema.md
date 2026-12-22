# db-schema.md - PostgreSQL 16 schema

Managed by Alembic (`apps/backend/alembic/versions/0001_initial.py`, SQLAlchemy 2.x models in `app/models/`). All PKs `uuid` (`gen_random_uuid()`, needs `pgcrypto` extension or PG16 built-in), all timestamps `timestamptz` UTC. Enums are stored as `varchar` + CHECK constraints (simpler migrations than PG enums).

## users
| col | type | notes |
|---|---|---|
| id | uuid PK | |
| username | varchar(64) UNIQUE NOT NULL | lowercased |
| email | varchar(255) NULL | |
| full_name | varchar(200) NULL | |
| password_hash | varchar(255) NOT NULL | argon2id (argon2-cffi) or bcrypt |
| role | varchar(16) NOT NULL | CHECK in (admin, operator, viewer) |
| is_active | bool NOT NULL default true | |
| must_change_password | bool default false | |
| failed_logins | int default 0; locked_until timestamptz NULL | lockout after 10 failures for 15 min |
| last_login_at, created_at, updated_at | timestamptz | |

## persons
| col | type | notes |
|---|---|---|
| id | uuid PK | |
| person_code | varchar(64) UNIQUE NOT NULL | student/teacher id, also CompreFace subject key |
| name | varchar(200) NOT NULL | |
| role | varchar(16) NOT NULL | CHECK in (student, teacher) |
| department | varchar(120) NULL | |
| email | varchar(255) NULL | optional contact |
| status | varchar(16) NOT NULL default 'active' | CHECK in (active, inactive). Inactive = not matched, history kept |
| consent_recorded_at | timestamptz NULL | when consent was documented |
| consent_reference | varchar(255) NULL | form id / ref (no scans stored here) |
| created_at, updated_at | timestamptz | |
| created_by | uuid FK users NULL | |
Indexes: `ix_persons_role`, `ix_persons_status`, trigram/`lower(name)` index for search (`CREATE INDEX ix_persons_name_lower ON persons (lower(name))`; ILIKE search acceptable at campus scale).

## person_images
| col | type | notes |
|---|---|---|
| id | uuid PK | |
| person_id | uuid FK persons NOT NULL (no DB cascade; service deletes) | |
| storage_key | varchar(255) NOT NULL | `enrollment/{person_id}/{id}.jpg` |
| sha256 | char(64) NOT NULL | UNIQUE (person_id, sha256) -> duplicate enrollment detection |
| engine | varchar(32) NOT NULL | engine that enrolled it |
| engine_face_id | varchar(128) NULL | CompreFace image_id or face_embeddings.id |
| original_filename | varchar(255) | |
| width, height | int | |
| quality_json | jsonb NULL | blur, face size, det score |
| status | varchar(16) default 'enrolled' | enrolled, failed, pending |
| created_at | timestamptz | |
Index: `ix_person_images_person_id`. Max 5 enrolled per person (enforced in service).

## cameras
| col | type | notes |
|---|---|---|
| id | uuid PK | |
| camera_code | varchar(64) UNIQUE NOT NULL | the spec's "camera_id" human key (e.g. `CAM-GATE-1`) |
| name | varchar(120) NOT NULL | |
| location | varchar(200) NOT NULL | |
| rtsp_url | text NULL | rtsp://, file path, or NULL for mobile pseudo-cameras. Contains credentials -> never returned to viewers: API masks userinfo (`rtsp://***@host/...`) for non-admin; internal endpoint returns full. Stored plaintext in DB (MVP); access restricted by RBAC and masked in API; see risk doc. |
| kind | varchar(16) default 'cctv' | cctv, mobile |
| active | bool default true | |
| status | varchar(16) default 'unknown' | online, offline, error, connecting, unknown (set by heartbeat) |
| last_heartbeat_at | timestamptz NULL | |
| last_frame_at | timestamptz NULL | |
| last_error | text NULL | |
| fps | real NULL | measured |
| config_json | jsonb default '{}' | per-camera overrides (frame_sample_rate, min_face_size, loop) |
| created_at, updated_at | timestamptz | |
Seed: one pseudo-camera per mobile location is NOT created; mobile recognize with free-text `location` stores `camera_id` NULL and `location_text`. A `kind='mobile'` camera may be created by admins to name mobile capture points.

## sightings
| col | type | notes |
|---|---|---|
| id | uuid PK | |
| person_id | uuid FK persons NULL | NULL for unknown |
| camera_id | uuid FK cameras NULL | NULL for ad-hoc mobile location |
| location_text | varchar(200) NULL | denormalized location at time of sighting (camera.location or user-chosen) - survives camera edits |
| source | varchar(16) NOT NULL | CHECK in (mobile_camera, cctv_rtsp, manual) |
| status | varchar(16) NOT NULL | CHECK in (identified, needs_review, unknown, confirmed, rejected) |
| seen_at | timestamptz NOT NULL | first hit time (frame timestamp) |
| last_seen_at | timestamptz NOT NULL | updated by dedup merges |
| hit_count | int NOT NULL default 1 | |
| confidence | real NOT NULL default 0 | normalized [0,1], best hit |
| native_score | real NULL | |
| engine | varchar(32) NOT NULL | |
| snapshot_path | varchar(255) NULL | storage key of face crop |
| bbox_json | jsonb NULL | `{"x","y","w","h","frame_w","frame_h","top_candidates":[{"person_id","confidence"}],"quality":{...},"review":{...}}` |
| track_id | varchar(100) NULL | worker track id |
| created_by | uuid FK users NULL | mobile operator |
| reviewed_by | uuid FK users NULL; reviewed_at timestamptz NULL; review_note text NULL | |
| created_at | timestamptz | |
Indexes: `ix_sightings_person_seen (person_id, seen_at DESC)`, `ix_sightings_camera_seen (camera_id, seen_at DESC)`, `ix_sightings_seen_at (seen_at DESC)`, `ix_sightings_status_seen (status, seen_at DESC)` (review queue), `ix_sightings_dedup (person_id, camera_id, last_seen_at DESC)`, `ix_sightings_track (camera_id, track_id) WHERE track_id IS NOT NULL`. CHECK: `(status IN ('unknown','rejected') AND person_id IS NULL) OR (status IN ('identified','needs_review','confirmed') AND person_id IS NOT NULL)`.

## recognition_events_raw (debug/audit)
| col | type | notes |
|---|---|---|
| id | uuid PK | |
| sighting_id | uuid FK sightings NULL (SET NULL) | |
| camera_id | uuid NULL | |
| source | varchar(16) | |
| engine | varchar(32) | |
| received_at | timestamptz default now() | |
| payload | jsonb | engine candidates (native + normalized), thresholds used, decision, dedup outcome, latency_ms, track_id, quality. No images, no embeddings. |
| image_key | varchar(255) NULL | only if `STORE_RAW_IMAGES` |
Index: `ix_raw_received_at (received_at)`; retention deletes by this.

## audit_logs
| col | type | notes |
|---|---|---|
| id | bigserial PK | |
| ts | timestamptz default now() | |
| actor_id | uuid NULL | |
| actor_username | varchar(64) NULL | denormalized; `worker` for service token |
| actor_role | varchar(16) NULL | |
| action | varchar(64) NOT NULL | see contracts.md list |
| target_type | varchar(32) NULL | person, user, camera, sighting, ... |
| target_id | varchar(64) NULL | |
| details | jsonb NULL | no PII beyond ids/codes |
| ip | inet NULL | |
| user_agent | varchar(255) NULL | |
| request_id | varchar(64) NULL | |
Indexes: `(ts DESC)`, `(actor_id, ts DESC)`, `(action, ts DESC)`, `(target_type, target_id)`. Append-only by convention: app DB role has INSERT/SELECT only on this table in prod hardening (documented; retention job uses a separate path via `DELETE` permitted for the owner role only).

## face_embeddings (opencv_sface engine)
| col | type | notes |
|---|---|---|
| id | uuid PK | = `engine_face_id` |
| person_id | uuid FK persons NOT NULL | |
| person_image_id | uuid FK person_images NULL | |
| model | varchar(64) NOT NULL | e.g. `sface_2021dec` - re-embed when model changes |
| embedding | bytea NOT NULL | 128 x float32 = 512 bytes, L2-normalized |
| created_at | timestamptz | |
Index: `ix_face_embeddings_person_id`. Embeddings are biometric templates: never returned by any API, never logged, included in backups (encrypted backup recommended), deleted on erasure.

## settings (optional, small)
`app_settings(key varchar PK, value jsonb, updated_at, updated_by)` - for runtime-editable thresholds is NOT in MVP; env only. Table omitted.

## Relationships
users 1-* sightings(reviewed_by/created_by); persons 1-* person_images, face_embeddings, sightings; cameras 1-* sightings; sightings 1-* recognition_events_raw. Deletions are service-driven (see erase_person), not FK cascades, so erasure is explicit and audited.

## Retention (jobs/retention.py)
Daily at `RETENTION_RUN_HOUR_UTC`: delete snapshot objects + null `sightings.snapshot_path` older than `RETENTION_SNAPSHOTS_DAYS`; delete `recognition_events_raw` older than `RETENTION_RAW_EVENTS_DAYS`; delete sightings older than `RETENTION_SIGHTINGS_DAYS`; delete `audit_logs` older than `RETENTION_AUDIT_DAYS`. Each run is itself audit-logged with counts.
