"""RQ job executed by `rq worker recognition`: forwards a face crop to the backend."""

from __future__ import annotations

import time
from typing import Any

from .backend_client import BackendClient, BackendClientError, BackendUnavailable
from .config import get_settings
from .logging import configure_logging, get_logger
from .metrics import RECOGNIZE_JOBS

log = get_logger("worker.jobs")
_client: BackendClient | None = None


def _get_client() -> BackendClient:
    global _client
    if _client is None:
        s = get_settings()
        configure_logging(s.log_level, "rq-worker")
        _client = BackendClient.from_settings(s)
    return _client


def recognize_crop(
    camera_id: str,
    track_id: str,
    bbox: tuple[float, float, float, float],
    frame_ts_iso: str,
    quality: dict[str, Any],
    crop_jpeg: bytes,
    frame_size: tuple[int, int] | None = None,
    client: BackendClient | None = None,
) -> dict[str, Any] | None:
    """POST the crop. 4xx are dropped (no retry); 5xx/timeouts are retried by the client and,
    if still failing, raised so RQ records the failure."""
    c = client or _get_client()
    meta = {
        "camera_id": camera_id,
        "track_id": track_id,
        "bbox": {"x": int(round(bbox[0])), "y": int(round(bbox[1])), "w": int(round(bbox[2])), "h": int(round(bbox[3]))},
        "frame_ts": frame_ts_iso,
        "frame_size": list(frame_size) if frame_size else None,
        "quality": quality,
        "source": "cctv_rtsp",
    }
    t0 = time.perf_counter()
    try:
        result = c.post_crop(crop_jpeg, meta)
    except BackendClientError as e:
        RECOGNIZE_JOBS.labels("rejected").inc()
        log.warning("recognize_rejected", camera_id=camera_id, track_id=track_id, error=str(e))
        return None
    except BackendUnavailable:
        RECOGNIZE_JOBS.labels("failed").inc()
        raise
    RECOGNIZE_JOBS.labels("ok").inc()
    log.info(
        "recognized",
        camera_id=camera_id,
        track_id=track_id,
        status=result.get("status"),
        deduplicated=result.get("deduplicated"),
        rtt_ms=round((time.perf_counter() - t0) * 1000, 1),
    )
    return result
