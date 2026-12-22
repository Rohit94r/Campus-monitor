"""Prometheus metrics for the worker process (served on WORKER_METRICS_PORT)."""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram, start_http_server

FRAMES = Counter("worker_frames_total", "Frames analysed (sampled)", ["camera"])
FACES = Counter("worker_faces_total", "Faces detected", ["camera"])
FACES_REJECTED = Counter(
    "worker_faces_rejected_total", "Faces rejected by quality filter", ["camera", "reason"]
)
CROPS_SENT = Counter("worker_crops_sent_total", "Crops enqueued for recognition", ["camera"])
CROPS_DROPPED = Counter(
    "worker_crops_dropped_total", "Crops dropped (queue backpressure / enqueue error)", ["camera"]
)
CAMERA_UP = Gauge("worker_camera_up", "1 if camera stream is online", ["camera"])
DETECT_SECONDS = Histogram(
    "worker_detect_seconds",
    "Face detection latency per sampled frame",
    ["camera"],
    buckets=(0.005, 0.01, 0.02, 0.035, 0.05, 0.075, 0.1, 0.15, 0.25, 0.5, 1.0, 2.5),
)
FRAME_PROCESS_SECONDS = Histogram(
    "worker_frame_process_seconds",
    "Full per-frame pipeline time (detect + quality + track + enqueue)",
    ["camera"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.2, 0.35, 0.5, 1.0, 2.5, 5.0),
)
SAMPLER_LAG = Gauge(
    "worker_sampler_lag_seconds",
    "How late the last sampled frame was processed vs. its schedule (grows when over capacity)",
    ["camera"],
)
LAST_FRAME_TS = Gauge(
    "worker_last_frame_timestamp_seconds", "Unix time of the last processed frame", ["camera"]
)
RECONNECTS = Counter("worker_reconnects_total", "Successful stream reconnections", ["camera"])
RECOGNIZE_JOBS = Counter("worker_recognize_jobs_total", "recognize_crop jobs", ["outcome"])

_started = False


def start_metrics_server(port: int) -> None:
    global _started
    if not _started and port > 0:
        start_http_server(port)
        _started = True
