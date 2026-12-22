"""Recognize flows: mobile/manual upload (largest face) and worker crops."""

from __future__ import annotations

import time
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.errors import APIError
from app.core.logging import get_logger
from app.models import Camera, PersonImage
from app.recognition import get_engine
from app.recognition.base import (
    BBox,
    DetectedFace,
    EngineError,
    NoFaceError,
    RecognitionEngine,
)
from app.recognition.quality import (
    blur_score,
    clamp_bbox,
    crop_with_margin,
    decode_image,
    encode_jpeg,
)
from app.services.decision import DISPLAY
from app.services.sightings import EngineResult, SightingResult, record_recognition

log = get_logger(__name__)


def result_payload(res: SightingResult, *, faces_detected: int = 1) -> dict[str, Any]:
    if res.discarded:
        return {
            "sighting_id": None,
            "status": "discarded",
            "display": "Discarded (camera policy: unknown faces are not stored)",
            "confidence": 0.0,
            "person": None,
            "candidates": [],
            "bbox": None,
            "camera_id": res.camera_id,
            "location": None,
            "source": "discarded",
            "deduplicated": False,
            "faces_detected": faces_detected,
            "seen_at": None,
            "discarded": True,
        }
    s, p = res.sighting, res.person
    bj = s.bbox_json or {}
    bbox = {k: bj[k] for k in ("x", "y", "w", "h")} if all(k in bj for k in "xywh") else None
    return {
        "sighting_id": s.id,
        "status": s.status,
        "display": DISPLAY.get(s.status, s.status),
        "confidence": round(float(s.confidence), 4),
        "person": (
            {
                "id": p.id,
                "person_code": p.person_code,
                "name": p.name,
                "role": p.role,
                "department": p.department,
            }
            if p is not None and s.person_id is not None
            else None
        ),
        "candidates": [
            {k: c[k] for k in ("person_id", "person_code", "name", "confidence")}
            for c in res.candidates
        ],
        "bbox": bbox,
        "camera_id": s.camera_id,
        "location": s.location_text,
        "source": s.source,
        "deduplicated": res.deduplicated,
        "faces_detected": faces_detected,
        "seen_at": s.seen_at,
    }


def _identify(engine: RecognitionEngine, data: bytes, top_k: int):
    t0 = time.perf_counter()
    try:
        faces = engine.identify(data, top_k=top_k)
    except NoFaceError:
        faces = []
    except EngineError as exc:
        log.error("engine_error", engine=engine.name, error=str(exc))
        raise APIError(503, "ENGINE_UNAVAILABLE", "Recognition engine unavailable") from exc
    return faces, (time.perf_counter() - t0) * 1000.0


def _guard_gallery(db: Session, engine: RecognitionEngine, faces) -> dict | None:
    """Never log a real person as 'unknown' because the engine gallery is not loaded.

    Engine gallery empty while enrolled images exist in the DB -> 503 GALLERY_NOT_READY (callers
    retry; run POST /engine/reindex if it persists). Both empty -> proceed, tagged `gallery_empty`.
    """
    if not faces or any(c for _, c in faces):
        return None
    try:
        size = engine.gallery_size()
    except Exception:  # pragma: no cover - best effort
        return None
    if size != 0:
        return None
    enrolled = db.scalar(
        select(func.count()).select_from(PersonImage).where(PersonImage.status == "enrolled")
    )
    if enrolled:
        log.error("gallery_not_ready", engine=engine.name, enrolled_images=enrolled)
        raise APIError(
            503,
            "GALLERY_NOT_READY",
            "Recognition gallery is not loaded yet; retry shortly (or run POST /engine/reindex)",
        )
    return {"reason": "gallery_empty"}


def resolve_camera(db: Session, camera_id: uuid.UUID | None) -> Camera | None:
    if camera_id is None:
        return None
    cam = db.get(Camera, camera_id)
    if cam is None:
        raise APIError(404, "NOT_FOUND", "Camera not found")
    return cam


def recognize_upload(
    db: Session,
    *,
    image_bytes: bytes,
    camera: Camera | None,
    location: str | None,
    created_by: uuid.UUID | None,
    redis=None,
    settings: Settings | None = None,
    engine: RecognitionEngine | None = None,
) -> tuple[SightingResult, int]:
    """Mobile/PWA upload: largest face only; returns (result, faces_detected).

    A mobile upload that names a CCTV camera keeps that camera's *location* but is not attributed
    to the camera itself (camera_id stays NULL), so CCTV camera status/counters only reflect the
    real stream; the sighting still carries source=mobile_camera."""
    settings = settings or get_settings()
    policy_camera = camera  # the selected camera's unknown_policy applies even if not attributed
    if camera is not None and camera.kind != "mobile":
        location = location or camera.location or camera.name
        camera = None
    engine = engine or get_engine(settings)
    try:
        img = decode_image(image_bytes)
    except EngineError:
        raise APIError(422, "INVALID_IMAGE", "Image could not be decoded") from None
    h, w = img.shape[:2]

    faces, latency = _identify(engine, image_bytes, settings.top_k)
    if not faces:
        raise APIError(422, "NO_FACE_DETECTED", "No face detected in the image")
    note = _guard_gallery(db, engine, faces)
    face, candidates = max(faces, key=lambda fc: fc[0].bbox.w * fc[0].bbox.h)
    bbox = clamp_bbox(face.bbox, w, h)
    if min(bbox.w, bbox.h) < settings.min_face_size_mobile:
        raise APIError(
            422,
            "FACE_TOO_SMALL",
            "Face is too small; move closer",
            {"face_size": min(bbox.w, bbox.h), "min": settings.min_face_size_mobile},
        )
    crop = crop_with_margin(img, bbox)
    blur = blur_score(crop)
    if blur < settings.blur_threshold:
        raise APIError(
            422,
            "FACE_TOO_BLURRY",
            "Face is too blurry; hold the camera steady",
            {"blur": round(blur, 1), "min": settings.blur_threshold},
        )
    res = record_recognition(
        db,
        engine_result=EngineResult(engine.name, candidates, latency, len(faces), face.score),
        camera=camera,
        source="mobile_camera",
        track_id=None,
        frame_ts=None,
        crop_bytes=encode_jpeg(crop),
        bbox=bbox,
        quality={
            "blur": round(blur, 1),
            "face_size": min(bbox.w, bbox.h),
            "det_score": face.score,
            **(note or {}),
        },
        location=location,
        frame_size=(w, h),
        frame_bytes=image_bytes,
        created_by=created_by,
        redis=redis,
        settings=settings,
        policy_camera=policy_camera,
    )
    return res, len(faces)


def recognize_crop(
    db: Session,
    *,
    crop_bytes: bytes,
    camera: Camera,
    track_id: str | None,
    bbox: dict | None,
    frame_ts: datetime | None,
    frame_size: tuple[int, int] | None,
    quality: dict | None,
    source: str = "cctv_rtsp",
    redis=None,
    settings: Settings | None = None,
    engine: RecognitionEngine | None = None,
) -> SightingResult:
    """Worker crop (already a face crop with margin): recognise its largest face."""
    settings = settings or get_settings()
    engine = engine or get_engine(settings)
    try:
        decode_image(crop_bytes)
    except EngineError:
        raise APIError(422, "INVALID_IMAGE", "Crop could not be decoded") from None
    faces, latency = _identify(engine, crop_bytes, settings.top_k)
    if not faces:
        raise APIError(422, "NO_FACE_DETECTED", "No face detected in the crop")
    note = _guard_gallery(db, engine, faces)
    if note:
        quality = {**(quality or {}), **note}
    face: DetectedFace
    face, candidates = max(faces, key=lambda fc: fc[0].bbox.w * fc[0].bbox.h)
    return record_recognition(
        db,
        engine_result=EngineResult(engine.name, candidates, latency, len(faces), face.score),
        camera=camera,
        source=source,
        track_id=track_id,
        frame_ts=frame_ts,
        crop_bytes=crop_bytes,
        bbox=bbox if bbox else BBox(face.bbox.x, face.bbox.y, face.bbox.w, face.bbox.h),
        quality=quality,
        frame_size=frame_size,
        redis=redis,
        settings=settings,
    )


def audit_action(db: Session, **kw) -> None:
    """Thin wrapper over app.services.audit.log_action (owned by backend-auth).

    Imported lazily so this module works before/without it; failure to audit must be visible in
    logs but never turns a successful recognition into an error.
    """
    try:
        from app.services.audit import log_action
    except ImportError:  # pragma: no cover - audit service not present
        log.warning("audit_service_missing", action=kw.get("action"))
        return
    log_action(db, **kw)
