"""Worker-facing endpoints (service token; never routed by Caddy)."""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.recognize import sniff_image
from app.core.config import get_settings
from app.core.deps import Principal, get_db, get_redis, get_service_principal
from app.core.errors import APIError
from app.core.logging import get_logger
from app.core.ratelimit import limiter
from app.models import Camera
from app.models.enums import CameraStatus
from app.models.types import utcnow
from app.schemas.recognition import CropMeta, HeartbeatIn, RecognizeResult
from app.services import recognize as svc

router = APIRouter()  # exempt from the default per-IP limit (service-token auth protects it)
log = get_logger(__name__)

MAX_CROP_BYTES = 2 * 1024 * 1024


@limiter.exempt
@router.get("/internal/cameras", tags=["internal"])
def internal_cameras(_: Principal = Depends(get_service_principal), db: Session = Depends(get_db)):
    cams = db.execute(
        select(Camera).where(Camera.active.is_(True)).order_by(Camera.camera_code)
    ).scalars()
    return {
        "cameras": [
            {
                "id": str(c.id),
                "camera_code": c.camera_code,
                "name": c.name,
                "location": c.location,
                "rtsp_url": c.rtsp_url,
                "active": c.active,
                "config": c.config_json or {},
            }
            for c in cams
            if c.rtsp_url  # mobile pseudo-cameras have nothing to ingest
        ]
    }


@limiter.exempt
@router.post("/internal/recognize-crop", response_model=RecognizeResult, tags=["internal"])
def internal_recognize_crop(
    crop: UploadFile = File(...),
    meta: str = Form(...),
    frame: UploadFile | None = File(None),
    _: Principal = Depends(get_service_principal),
    db: Session = Depends(get_db),
    redis=Depends(get_redis),
):
    settings = get_settings()
    try:
        m = CropMeta.model_validate(json.loads(meta))
    except (ValueError, ValidationError) as exc:
        raise APIError(422, "VALIDATION_ERROR", f"invalid meta: {str(exc)[:200]}") from None
    data = crop.file.read(MAX_CROP_BYTES + 1)
    if len(data) > MAX_CROP_BYTES:
        raise APIError(413, "PAYLOAD_TOO_LARGE", "Crop too large")
    sniff_image(data)
    camera = svc.resolve_camera(db, m.camera_id)
    res = svc.recognize_crop(
        db,
        crop_bytes=data,
        camera=camera,
        track_id=m.track_id,
        bbox=m.bbox.model_dump() if m.bbox else None,
        frame_ts=m.frame_ts,
        frame_size=m.frame_size,
        quality=m.quality,
        source=m.source,
        redis=redis,
        settings=settings,
    )
    return svc.result_payload(res)


@limiter.exempt
@router.post("/internal/cameras/{camera_id}/heartbeat", status_code=204, tags=["internal"])
def internal_heartbeat(
    camera_id: uuid.UUID,
    body: HeartbeatIn,
    _: Principal = Depends(get_service_principal),
    db: Session = Depends(get_db),
):
    cam = db.get(Camera, camera_id)
    if cam is None:
        raise APIError(404, "NOT_FOUND", "Camera not found")
    cam.status = CameraStatus(body.status).value
    cam.last_heartbeat_at = utcnow()
    if body.fps is not None:
        cam.fps = body.fps
    if body.last_frame_at is not None:
        cam.last_frame_at = body.last_frame_at
    cam.last_error = body.error if body.status in ("error", "offline") else None
    db.commit()
    return Response(status_code=204)
