"""Capture loop: RTSP / HTTP MJPEG / local video file (looped) with reconnect and sampling."""

from __future__ import annotations

import os
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import cv2

from . import metrics
from .config import Settings
from .logging import get_logger
from .pipeline import FramePipeline

log = get_logger("worker.capture")


def is_file_source(url: str) -> bool:
    return url.startswith("file://") or "://" not in url


def normalize_source(url: str) -> str:
    return url[len("file://") :] if url.startswith("file://") else url


def open_capture(url: str, settings: Settings | None = None):
    """Open with the FFmpeg backend. OPENCV_FFMPEG_CAPTURE_OPTIONS must be set BEFORE open."""
    if settings is not None and not is_file_source(url):
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = settings.ffmpeg_capture_options
    return cv2.VideoCapture(normalize_source(url), cv2.CAP_FFMPEG)


class SampleClock:
    """Decides which frames to analyse: at most `rate` frames per second of wall time."""

    def __init__(self, rate: float):
        self.interval = 1.0 / rate if rate > 0 else 0.0
        self._next: float | None = None

    def due(self, now: float) -> bool:
        if self._next is None or now >= self._next:
            nxt = now + self.interval if self._next is None else self._next + self.interval
            if now - nxt > self.interval:  # stalled: do not burst to catch up
                nxt = now + self.interval
            self._next = nxt
            return True
        return False


class Backoff:
    def __init__(self, minimum: float, maximum: float, jitter: float = 0.2, rng=random.random):
        self.min, self.max, self.jitter, self._rng = minimum, maximum, jitter, rng
        self.attempt = 0

    def next(self) -> float:
        base = min(self.max, self.min * (2**self.attempt))
        self.attempt += 1
        return base * (1 + self.jitter * (self._rng() * 2 - 1))

    def reset(self) -> None:
        self.attempt = 0


@dataclass
class CameraState:
    status: str = "connecting"  # connecting|online|offline|error
    frames_processed: int = 0
    faces_detected: int = 0
    last_frame_at: datetime | None = None
    error: str | None = None
    fps: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "status": self.status,
                "fps": round(self.fps, 2),
                "last_frame_at": self.last_frame_at.isoformat() if self.last_frame_at else None,
                "frames_processed": self.frames_processed,
                "faces_detected": self.faces_detected,
                "error": self.error,
            }

    def set(self, **kw) -> None:
        with self._lock:
            for k, v in kw.items():
                setattr(self, k, v)


class CaptureWorker(threading.Thread):
    """One thread per camera."""

    def __init__(
        self,
        camera: dict[str, Any],
        settings: Settings,
        pipeline: FramePipeline,
        *,
        capture_factory: Callable[[str], Any] | None = None,
        sleep: Callable[[float], None] | None = None,
    ):
        super().__init__(name=f"capture-{camera['id'][:8]}", daemon=True)
        self.camera = camera
        self.camera_id = camera["id"]
        self.url = camera["rtsp_url"]
        self.s = settings
        self.pipeline = pipeline
        cfg = camera.get("config") or {}
        self.loop_file = bool(cfg.get("loop", True))
        self.clock = SampleClock(float(cfg.get("sample_rate") or settings.frame_sample_rate))
        self.backoff = Backoff(settings.backoff_min, settings.backoff_max)
        self.state = CameraState()
        self._stop_evt = threading.Event()
        self._factory = capture_factory or (lambda u: open_capture(u, settings))
        self._sleep = sleep or self._stop_evt.wait
        self._fps_window: list[float] = []
        self._down_since: float | None = None  # monotonic time of the last failure
        self._pending_recovery = False

    # public API used by the supervisor
    def stop(self) -> None:
        self._stop_evt.set()

    def snapshot(self) -> dict[str, Any]:
        return self.state.snapshot()

    def run(self) -> None:
        cid = self.camera_id
        log.info("capture_start", camera_id=cid, url=redact(self.url))
        while not self._stop_evt.is_set():
            self.state.set(status="connecting")
            cap = None
            try:
                cap = self._factory(self.url)
                if not cap.isOpened():
                    raise ConnectionError("could not open stream")
                self.backoff.reset()
                self.state.set(status="online", error=None)
                metrics.CAMERA_UP.labels(cid).set(1)
                self._pending_recovery = self._down_since is not None  # real failure only; logged on the first real frame
                log.info("capture_connected", camera_id=cid, url=redact(self.url))
                if self._read_loop(cap):  # looped file restarted: reopen immediately, no backoff/offline
                    try:
                        self.pipeline.flush(time.monotonic())
                    except Exception:  # noqa: S110
                        pass
                    continue
            except Exception as e:
                self.state.set(status="error", error=str(e)[:200])
                log.warning("capture_error", camera_id=cid, error=str(e))
                if self._down_since is None:
                    self._down_since = time.monotonic()
            finally:
                metrics.CAMERA_UP.labels(cid).set(0)
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:  # noqa: S110
                        pass
            if self._stop_evt.is_set():
                break
            delay = self.backoff.next()
            if self.state.status != "error":
                self.state.set(status="offline")
            log.info("capture_reconnect", camera_id=cid, delay=round(delay, 2))
            self._sleep(delay)
        try:
            self.pipeline.flush(time.monotonic())
        except Exception:  # noqa: S110
            pass
        self.state.set(status="offline")
        log.info("capture_stopped", camera_id=cid)

    def _read_loop(self, cap) -> bool:
        """Return True if a looped file hit EOF and should be reopened immediately."""
        is_file = is_file_source(self.url)
        native_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        if native_fps <= 1 or native_fps > 240:
            native_fps = 25.0
        frame_interval = 1.0 / native_fps
        fails = 0
        next_frame_at = time.monotonic()
        while not self._stop_evt.is_set():
            if not cap.grab():
                if is_file and self.loop_file:
                    return True
                fails += 1
                if fails >= 3 or is_file:
                    raise ConnectionError("stream ended / read failed")
                continue
            fails = 0
            if is_file:  # play mock files in real time
                next_frame_at += frame_interval
                delay = next_frame_at - time.monotonic()
                if delay > 0:
                    if self._stop_evt.wait(delay):
                        return False
                else:
                    next_frame_at = time.monotonic()
            now = time.monotonic()
            if not self.clock.due(now):
                continue
            ok, frame = cap.retrieve()
            if not ok or frame is None:
                continue
            t_proc = time.monotonic()
            stats = self.pipeline.process(frame, now, datetime.now(UTC))
            metrics.FRAMES.labels(self.camera_id).inc()
            metrics.SAMPLER_LAG.labels(self.camera_id).set(max(0.0, t_proc - now))
            metrics.LAST_FRAME_TS.labels(self.camera_id).set(time.time())
            if self._pending_recovery:
                self._pending_recovery = False
                downtime = time.monotonic() - self._down_since if self._down_since else 0.0
                self._down_since = None
                metrics.RECONNECTS.labels(self.camera_id).inc()
                log.info(
                    "capture_recovered", camera_id=self.camera_id, downtime_seconds=round(downtime, 1)
                )
            self._fps_window = [t for t in self._fps_window if now - t < 10] + [now]
            with self.state._lock:
                self.state.frames_processed += 1
                self.state.faces_detected += stats.faces
                self.state.last_frame_at = datetime.now(UTC)
                span = now - self._fps_window[0]
                self.state.fps = (len(self._fps_window) - 1) / span if span > 0 else 0.0
        return False


def redact(url: str) -> str:
    """Strip credentials from rtsp://user:pass@host URLs for logs."""
    if "://" in url and "@" in url.split("://", 1)[1].split("/", 1)[0]:
        scheme, rest = url.split("://", 1)
        return f"{scheme}://***@{rest.split('@', 1)[1]}"
    return url
