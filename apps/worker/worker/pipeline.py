"""Per-camera frame pipeline: detect -> quality filter -> track -> enqueue crops."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

import cv2
import numpy as np

from . import metrics
from .config import Settings
from .logging import get_logger
from .quality import QualityParams, assess
from .tracker import Detection, IoUTracker, SendItem

log = get_logger("worker.pipeline")


class Sender(Protocol):
    def send(self, job_args: dict) -> bool:
        """Enqueue a recognition job. Return False if dropped."""


class RqSender:
    """Enqueues `worker.jobs.recognize_crop` on a Redis RQ queue, with backpressure."""

    def __init__(self, queue, max_len: int = 200, camera_label: str = ""):
        self.queue = queue
        self.max_len = max_len

    def send(self, job_args: dict) -> bool:
        from .jobs import recognize_crop

        if len(self.queue) > self.max_len:
            return False
        self.queue.enqueue(
            recognize_crop, **job_args, job_timeout=60, result_ttl=0, failure_ttl=3600
        )
        return True


def crop_with_margin(
    frame: np.ndarray, bbox: tuple[float, float, float, float], margin: float
) -> np.ndarray:
    h, w = frame.shape[:2]
    x, y, bw, bh = bbox
    x0 = max(0, int(x - bw * margin))
    y0 = max(0, int(y - bh * margin))
    x1 = min(w, int(x + bw * (1 + margin)))
    y1 = min(h, int(y + bh * (1 + margin)))
    return frame[y0:y1, x0:x1]


@dataclass
class FrameStats:
    faces: int = 0
    accepted: int = 0
    sent: int = 0


class FramePipeline:
    def __init__(
        self,
        camera_id: str,
        settings: Settings,
        detector,
        sender: Sender,
        *,
        min_face_size: int | None = None,
        clock: Callable[[], float] | None = None,
    ):
        self.camera_id = camera_id
        self.s = settings
        self.detector = detector
        self.sender = sender
        self.params = QualityParams(
            min_face_size or settings.min_face_size,
            settings.blur_threshold,
            settings.max_yaw_proxy,
        )
        self.tracker = IoUTracker(
            camera_id,
            iou_threshold=settings.track_iou_threshold,
            max_age=settings.track_max_age,
            quality_window=settings.track_quality_window,
            recognize_interval=settings.recognize_interval,
        )

    def process(
        self, frame: np.ndarray, now: float, frame_ts: datetime | None = None
    ) -> FrameStats:
        frame_ts = frame_ts or datetime.now(UTC)
        stats = FrameStats()
        t_det = time.perf_counter()
        faces = self.detector.detect(frame)
        metrics.DETECT_SECONDS.labels(self.camera_id).observe(time.perf_counter() - t_det)
        stats.faces = len(faces)
        metrics.FACES.labels(self.camera_id).inc(len(faces))
        dets: list[Detection] = []
        for f in faces:
            crop = crop_with_margin(frame, f.bbox, self.s.crop_margin)
            # blur is measured on the tight face box, not the margin crop
            tight = crop_with_margin(frame, f.bbox, 0.0)
            q = assess(tight, f.w, f.h, f.score, f.landmarks, self.params)
            if not q.ok:
                metrics.FACES_REJECTED.labels(self.camera_id, q.reason).inc()
                dets.append(Detection(f.bbox, None))
                continue
            stats.accepted += 1
            payload = {
                "crop": crop,
                "quality": {
                    "blur": round(q.blur, 2),
                    "face_size": q.face_size,
                    "det_score": round(f.score, 4),
                },
                "frame_size": (frame.shape[1], frame.shape[0]),
                "frame_ts": frame_ts,
            }
            dets.append(Detection(f.bbox, q.score, payload))
        for item in self.tracker.update(now, dets):
            if self._dispatch(item):
                stats.sent += 1
        metrics.FRAME_PROCESS_SECONDS.labels(self.camera_id).observe(time.perf_counter() - t_det)
        return stats

    def flush(self, now: float) -> int:
        return sum(1 for item in self.tracker.flush(now) if self._dispatch(item))

    def _dispatch(self, item: SendItem) -> bool:
        p = item.payload
        ok, buf = cv2.imencode(".jpg", p["crop"], [cv2.IMWRITE_JPEG_QUALITY, self.s.jpeg_quality])
        if not ok:
            return False
        args = dict(
            camera_id=self.camera_id,
            track_id=item.track_id,
            bbox=item.bbox,
            frame_ts_iso=p["frame_ts"].isoformat(),
            quality=p["quality"],
            crop_jpeg=buf.tobytes(),
            frame_size=p["frame_size"],
        )
        try:
            sent = self.sender.send(args)
        except Exception as e:  # redis down etc.; never kill the capture thread
            log.warning("enqueue_failed", camera_id=self.camera_id, error=str(e))
            sent = False
        if sent:
            metrics.CROPS_SENT.labels(self.camera_id).inc()
        else:
            metrics.CROPS_DROPPED.labels(self.camera_id).inc()
        return sent
