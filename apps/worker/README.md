# CampusFace worker (RTSP / video ingestion)

Separate Python 3.12 package (does not import the backend). Reads active cameras from the
backend, captures frames, detects faces (OpenCV YuNet), filters quality, tracks faces and sends
at most one best crop per track per `TRACK_RECOGNIZE_INTERVAL_SECONDS` to the backend for 1:N
recognition. The backend makes the decision, dedups and stores sightings.

```
supervisor (polls GET /internal/cameras every WORKER_CAMERA_REFRESH_SECONDS)
  -> 1 CaptureWorker thread / camera: cv2.VideoCapture(FFmpeg) -> sample at FRAME_SAMPLE_RATE
     -> YuNet detect -> quality filter (size, blur, frontal) -> IoU tracker (best crop per track)
     -> RQ enqueue worker.jobs.recognize_crop  (Redis queue `recognition`)
rq worker recognition -> POST /internal/recognize-crop (Bearer SERVICE_TOKEN)
heartbeat thread      -> POST /internal/cameras/{id}/heartbeat + touches /tmp/worker.alive
```

## Processes (two containers, one image)

| Container | Command | Role |
|---|---|---|
| `worker` | `python -m worker.main` (alias `python -m worker.supervisor`) | supervisor + capture threads + heartbeat + metrics on `:9100` |
| `rq-worker` | `rq worker -u $REDIS_URL recognition` | executes `recognize_crop` jobs |

Decision: two processes. Capture is CPU-bound and must never block on HTTP; recognition calls
can take 100 ms to seconds (CompreFace), and we scale them independently
(`docker compose up --scale rq-worker=3`).

**Why RQ instead of calling the backend directly?** (1) decouples frame rate from recognition
latency, (2) bounded backpressure (`WORKER_MAX_QUEUE_LEN`, default 200, crops are dropped and
counted in `worker_crops_dropped_total` rather than blocking capture), (3) retries and a failed-job
registry survive backend restarts, (4) recognition concurrency scales by adding rq workers.
Cost: one more Redis hop (~1 ms) and crops (~60 KB) pass through Redis; acceptable at MVP volumes
(one crop per person per 10 s per camera).

## Behaviour details

- **Sources**: `rtsp://...` (TCP by default via `OPENCV_FFMPEG_CAPTURE_OPTIONS`), `http(s)://` MJPEG,
  or a filesystem path / `file://` mock video (looped, played in real time). Per-camera
  `config` JSON may override `sample_rate`, `loop`, `min_face_size`.
- **Reconnect**: exponential backoff `RECONNECT_BACKOFF_MIN_SECONDS`..`MAX` with 20% jitter;
  status `connecting|online|offline|error` goes out with the heartbeat. Frames are `grab()`bed
  continuously (no buffer lag) and `retrieve()`d only at the sampling interval.
- **Quality**: reject if `min(w,h) < MIN_FACE_SIZE`; Laplacian variance (112x112 grayscale)
  `< BLUR_THRESHOLD`; yaw proxy `|nose_x - eye_mid_x| / inter-ocular > 0.45`. Quality score
  = det_score * min(1,size/160) * min(1,blur/(2*BLUR_THRESHOLD)) * (1-yaw).
- **Tracking**: greedy IoU (`TRACK_IOU_THRESHOLD`), tracks expire after `TRACK_MAX_AGE_SECONDS`.
  A new track buffers `TRACK_QUALITY_WINDOW_FRAMES` accepted detections then sends the best; a
  track that ends earlier still flushes its best crop once; a visible track is re-sent every
  `TRACK_RECOGNIZE_INTERVAL_SECONDS`. Server-side dedup (`DEDUP_WINDOW_SECONDS`) is a second layer.
- **Privacy**: logs never contain images or tokens; RTSP credentials are redacted in logs.
  Face crops are only sent to the backend over the internal docker network.
- **Models**: YuNet `face_detection_yunet_2023mar.onnx` at `YUNET_MODEL_PATH`; if missing it is
  downloaded to `MODELS_DIR` and SHA-256 verified (same URL/hash as `docs/research-notes.md`).
  In compose `./models` is mounted read-only, so run `make models` first.

## Environment

`BACKEND_INTERNAL_URL`, `SERVICE_TOKEN` (required), `REDIS_URL` or `REDIS_HOST`/`REDIS_PASSWORD`,
`WORKER_RQ_QUEUE`, `WORKER_CAMERA_REFRESH_SECONDS`, `WORKER_HEARTBEAT_SECONDS`,
`WORKER_MAX_CAMERAS`, `WORKER_METRICS_PORT` (9100), `WORKER_MAX_QUEUE_LEN`,
`WORKER_DETECT_MAX_SIDE` (960; frames larger than this are downscaled for detection only),
`RTSP_TRANSPORT`, `RTSP_OPEN_TIMEOUT_MS`, `RTSP_READ_TIMEOUT_MS`, `RECONNECT_BACKOFF_*`,
`FRAME_SAMPLE_RATE`, `MIN_FACE_SIZE`, `BLUR_THRESHOLD`, `TRACK_*`, `YUNET_*`, `MODELS_DIR`, `LOG_LEVEL`.

Metrics (`:9100`): `worker_frames_total{camera}`, `worker_faces_total{camera}`,
`worker_faces_rejected_total{camera,reason}`, `worker_crops_sent_total`,
`worker_crops_dropped_total`, `worker_camera_up{camera}`, `worker_recognize_jobs_total{outcome}`.

## Probe a stream

```bash
cd apps/worker && uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e '.[dev]'
MODELS_DIR=../../models YUNET_MODEL_PATH=../../models/face_detection_yunet_2023mar.onnx \
  .venv/bin/python -m worker.probe rtsp://user:pass@192.168.1.10:554/stream1 --seconds 15 --save-crops /tmp/crops
.venv/bin/python -m worker.probe ../../data/mock-videos/gate.mp4
```
Prints one JSON line per analysed frame (bbox, det_score, quality verdict, blur, size, yaw proxy)
and a summary. It does not talk to the backend or Redis.

## Tests

`.venv/bin/pytest && .venv/bin/ruff check .` (tracker, quality, sampling/backoff, backend client
with respx, supervisor and capture thread with fake captures, RQ enqueue with fakeredis).

## Capacity and scaling notes (estimates, measure on your hardware)

YuNet on CPU takes roughly 5-15 ms per 640 px frame per core (more at 1080p even with the 960 px
downscale). Rough budget with the CompreFace engine on a 4 vCPU / 8 GB VPS (CompreFace itself
needs ~2-3 GB and 1-2 cores while recognising):

| Cameras | FRAME_SAMPLE_RATE | Worker CPU (approx) | Verdict |
|---|---|---|---|
| 2 | 2 fps | ~0.2 core | comfortable |
| 6 | 2 fps | ~0.6-0.8 core | recommended max (`WORKER_MAX_CAMERAS=6`) |
| 10 | 1 fps | ~0.6-0.8 core | OK, slower reaction (<=1 s granularity) |
| 16+ | any | >1.5 core, RTSP decode dominates | move worker to its own box |

RTSP H.264 decode (FFmpeg, 1080p) costs ~0.1-0.25 core per camera regardless of sample rate
because every frame must be decoded; prefer camera sub-streams (640x360 to 720p), which also fixes
small-face problems only if the camera is close - faces must still be >= `MIN_FACE_SIZE` px.
Reduce load with lower `FRAME_SAMPLE_RATE`, sub-streams, or per-camera `min_face_size`.

Move to GPU / InsightFace when: more than ~10 cameras per host, recognition latency (p95) exceeds
a few seconds, or crowded scenes with many faces per frame. Next steps: run the detector in a
GPU service (InsightFace SCRFD/RetinaFace + ArcFace via ONNX Runtime CUDA, or CompreFace GPU build),
batch crops, and shard cameras across worker replicas (supervisor currently runs all active cameras;
sharding by camera id hash is a documented follow-up, not implemented).

## Known limitations

- One detector instance per camera thread (memory ~30 MB each); no cross-camera re-identification.
- IoU tracking only (no appearance features); fast movement at 1-2 fps can split a track, which the
  backend dedup window absorbs.
- Python threads: OpenCV releases the GIL in decode/inference, but heavy cameras per process are
  limited; scale with more worker containers and per-container camera sharding (not implemented).
