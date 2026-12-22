# Known limitations

Honest list of what this MVP does not do or does only partially. "STUB" marks something present but not
production-grade, with the next step.

## Recognition accuracy
* **CompreFace false accepts.** The default CompreFace FaceNet build scores some look-alikes very high. On the demo
  set (18 known, 8 unknown probes) the unknown `John_Ashcroft__1` matched `S1002` at raw similarity 0.977, a
  1-in-8 impostor false accept even at `MATCH_THRESHOLD_COMPREFACE=0.94`. Known probes scored >= 0.948, so the
  separation on this set is nil. Use CompreFace only with human review of `needs_review`, or evaluate a stronger
  model (InsightFace/ArcFace variants are research/non-commercial licensed: legal review first). The demo on the
  `compreface` engine therefore reports 15/16 checks (the unknown-not-misidentified check fails).
* **SFace thresholds are thinly validated.** With 6 enrolled people the best impostor score was 0.708 against
  `MATCH_THRESHOLD=0.80` (gap about 0.09). With hundreds or thousands of enrolled people impostor maxima rise
  and the gap shrinks. Defaults (0.80 / 0.60) are starting points: run `scripts/demo/calibrate.py` with your
  own enrollment photos and held-out photos before relying on automatic identification, and keep the review queue on.
* No liveness / anti-spoofing: a photo of a person can be recognized. Not an access-control system.
* Twins, relatives, masks, low light, steep camera angles and motion blur degrade results (`docs/risk-and-privacy.md`).
* The blur filter (`BLUR_THRESHOLD=60`, variance of Laplacian on a 112x112 resize) is tuned only on synthetic demo loops;
  it dropped about 21% of faces on one demo camera. Re-tune on real CCTV footage. The worker `too_small` filter is
  unit-tested but not exercised by the demo videos (faces there are 240-260 px).

## Platform and testing
* **CompreFace was tested only under emulation or not at all on arm64** (no official arm64 images). The compreface
  engine, `scripts/ops/compreface-key.sh`, and the CompreFace healthcheck were validated against an emulated amd64 stack
  by the integration pass, not on a real amd64 VPS. Do a UAT on the VPS before go-live.
* The production Caddyfile / HTTPS path, `bootstrap-vps.sh`, backup/restore on a real Ubuntu host were not exercised end to end
  on a fresh VPS (they were exercised in the local Docker stack only).
* The Expo app type-checks and bundles but was not run on a physical device (camera permissions untested).
* No GPU path was tested. GPU upgrade: CompreFace `-gpu` core images (NVIDIA), or move SFace to ONNX Runtime CUDA.

## Scale and capacity
* Measured on arm64 (3 cameras, 720p, 2 fps): about 12% of one core per camera in the worker, detection ~23 ms/frame.
  Planning figure for a 4 vCPU / 8 GB VPS with the SFace engine: **about 10 cameras at 720p / 2 fps**. This was
  extrapolated, not stress-tested. Frames are fully decoded before sampling, so use camera sub-streams or lower
  resolution (1080p H.264 decode dominates). With CompreFace in the same box (it needs ~4 GB) expect fewer cameras.
  Beyond that: more worker hosts (each takes a camera subset), a GPU, or a dedicated CompreFace VM.
* The SFace index is an in-memory numpy matrix: fine to roughly 50k enrolled faces; beyond that use pgvector/FAISS.
* Single Postgres/Redis/MinIO instances, no replication or HA.

## Operations
* **No worker heartbeat counters** beyond `worker_camera_up`, `worker_last_frame_timestamp_seconds` and reconnect counters; no
  alerting stack ships with the project (add Prometheus + Alertmanager, scrape with `METRICS_TOKEN`). The recognition
  round-trip is logged (`rtt_ms` in the rq-worker log) but not exported as a histogram because RQ forks a process per job.
* No off-site backup target, WAF, SSO/2FA. Tokens are 60 minute JWTs without a server-side session store: logout only
  clears the cookie. A password change or admin reset does revoke all older tokens (`password_changed_at`).
* Account policy is basic: 10+ characters, a small common-password denylist, two character classes. The first-login
  change is enforced by the API (`403 PASSWORD_CHANGE_REQUIRED`) but the dashboard has no dedicated change-password
  screen yet (STUB: use `POST /auth/change-password`; next step is a frontend page).
* Erasure: the person, images, vectors, snapshots, sightings, raw events and candidate references in other rows are
  removed immediately, but **backups keep erased data until they expire** (`BACKUP_KEEP_DAYS`).
* The `/docs` page is public in the dev stack; production disables it unless `ENABLE_DOCS=true`.
* Mobile uploads that name a CCTV camera keep its location but are not attributed to that camera.
* A gallery that is empty because nobody is enrolled yet tags sightings `reason: gallery_empty`; a gallery that is
  not yet loaded returns `503 GALLERY_NOT_READY` instead of logging unknowns.
