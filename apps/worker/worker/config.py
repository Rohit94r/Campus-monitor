"""Worker configuration read from environment variables (names per docs/contracts.md)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from urllib.parse import quote


def _f(name: str, default: float) -> float:
    raw = os.environ.get(name, "")
    return float(raw) if raw.strip() else default


def _i(name: str, default: int) -> int:
    raw = os.environ.get(name, "")
    return int(float(raw)) if raw.strip() else default


def _s(name: str, default: str) -> str:
    raw = os.environ.get(name, "")
    return raw if raw.strip() else default


@dataclass(frozen=True)
class Settings:
    backend_url: str = "http://backend:8000"
    service_token: str = ""
    redis_url: str = "redis://redis:6379/0"
    rq_queue: str = "recognition"
    camera_refresh_seconds: float = 30.0
    heartbeat_seconds: float = 15.0
    max_cameras: int = 6
    alive_file: str = "/tmp/worker.alive"
    metrics_port: int = 9100
    max_queue_len: int = 200

    rtsp_transport: str = "tcp"
    rtsp_open_timeout_ms: int = 10000
    rtsp_read_timeout_ms: int = 10000
    backoff_min: float = 1.0
    backoff_max: float = 60.0

    frame_sample_rate: float = 2.0
    min_face_size: int = 80
    blur_threshold: float = 60.0
    max_yaw_proxy: float = 0.45
    detect_max_side: int = 960
    recognize_interval: float = 10.0
    track_max_age: float = 3.0
    track_iou_threshold: float = 0.3
    track_quality_window: int = 5
    crop_margin: float = 0.25
    jpeg_quality: int = 85

    models_dir: str = "/models"
    yunet_model_path: str = "/models/face_detection_yunet_2023mar.onnx"
    yunet_score_threshold: float = 0.8

    log_level: str = "INFO"
    extra: dict = field(default_factory=dict)

    @property
    def ffmpeg_capture_options(self) -> str:
        return (
            f"rtsp_transport;{self.rtsp_transport}"
            f"|timeout;{self.rtsp_open_timeout_ms * 1000}"
            f"|stimeout;{self.rtsp_read_timeout_ms * 1000}"
        )


def _redis_url() -> str:
    explicit = os.environ.get("REDIS_URL", "").strip()
    if explicit:
        return explicit
    host = _s("REDIS_HOST", "redis")
    port = _i("REDIS_PORT", 6379)
    pw = os.environ.get("REDIS_PASSWORD", "")
    auth = f":{quote(pw, safe='')}@" if pw else ""
    return f"redis://{auth}{host}:{port}/0"


def load_settings() -> Settings:
    models_dir = _s("MODELS_DIR", "/models")
    return Settings(
        backend_url=_s("BACKEND_INTERNAL_URL", "http://backend:8000").rstrip("/"),
        service_token=os.environ.get("SERVICE_TOKEN", ""),
        redis_url=_redis_url(),
        rq_queue=_s("WORKER_RQ_QUEUE", "recognition"),
        camera_refresh_seconds=_f("WORKER_CAMERA_REFRESH_SECONDS", 30),
        heartbeat_seconds=_f("WORKER_HEARTBEAT_SECONDS", 15),
        max_cameras=_i("WORKER_MAX_CAMERAS", 6),
        alive_file=_s("WORKER_ALIVE_FILE", "/tmp/worker.alive"),
        metrics_port=_i("WORKER_METRICS_PORT", 9100),
        max_queue_len=_i("WORKER_MAX_QUEUE_LEN", 200),
        rtsp_transport=_s("RTSP_TRANSPORT", "tcp"),
        rtsp_open_timeout_ms=_i("RTSP_OPEN_TIMEOUT_MS", 10000),
        rtsp_read_timeout_ms=_i("RTSP_READ_TIMEOUT_MS", 10000),
        backoff_min=_f("RECONNECT_BACKOFF_MIN_SECONDS", 1),
        backoff_max=_f("RECONNECT_BACKOFF_MAX_SECONDS", 60),
        frame_sample_rate=_f("FRAME_SAMPLE_RATE", 2),
        min_face_size=_i("MIN_FACE_SIZE", 80),
        blur_threshold=_f("BLUR_THRESHOLD", 60.0),
        detect_max_side=_i("WORKER_DETECT_MAX_SIDE", 960),
        recognize_interval=_f("TRACK_RECOGNIZE_INTERVAL_SECONDS", 10),
        track_max_age=_f("TRACK_MAX_AGE_SECONDS", 3),
        track_iou_threshold=_f("TRACK_IOU_THRESHOLD", 0.3),
        track_quality_window=_i("TRACK_QUALITY_WINDOW_FRAMES", 5),
        models_dir=models_dir,
        yunet_model_path=_s(
            "YUNET_MODEL_PATH", os.path.join(models_dir, "face_detection_yunet_2023mar.onnx")
        ),
        yunet_score_threshold=_f("YUNET_SCORE_THRESHOLD", 0.8),
        log_level=_s("LOG_LEVEL", "INFO"),
    )


@lru_cache
def get_settings() -> Settings:
    return load_settings()
