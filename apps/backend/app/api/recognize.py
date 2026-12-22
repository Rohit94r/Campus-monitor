"""POST /recognize: mobile / PWA upload (operator). Largest face only; always logs a sighting."""

from __future__ import annotations

import io
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from PIL import Image, UnidentifiedImageError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import Principal, get_db, get_redis, require_role
from app.core.errors import APIError
from app.core.ratelimit import limiter
from app.schemas.recognition import RecognizeResult
from app.services import recognize as svc

router = APIRouter()


SNIFF_MIME = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}


def sniff_image(data: bytes, allowed: list[str] | None = None) -> None:
    """Validate by content (not client Content-Type): Pillow format allowlist + pixel cap,
    checked on the header only, BEFORE any cv2.imdecode."""
    from app.services.enrollment import MAX_PIXELS

    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt, (w, h) = img.format, img.size
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
        raise APIError(422, "INVALID_IMAGE", "Not a valid image") from None
    mime = SNIFF_MIME.get(fmt or "")
    if mime is None or (allowed is not None and mime not in allowed):
        raise APIError(415, "UNSUPPORTED_MEDIA_TYPE", "Allowed formats: jpeg, png, webp")
    if w * h > MAX_PIXELS:
        raise APIError(413, "PAYLOAD_TOO_LARGE", "Image dimensions too large")


def read_image_upload(file: UploadFile, max_bytes: int, allowed: list[str]) -> bytes:
    if (file.content_type or "").lower() not in allowed:
        raise APIError(415, "UNSUPPORTED_MEDIA_TYPE", f"Allowed types: {', '.join(allowed)}")
    data = file.file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise APIError(413, "PAYLOAD_TOO_LARGE", f"Image exceeds {max_bytes // (1024 * 1024)} MB")
    if not data:
        raise APIError(422, "VALIDATION_ERROR", "Empty image")
    sniff_image(data, allowed)
    return data


@router.post("/recognize", response_model=RecognizeResult, tags=["recognize"])
@limiter.limit(lambda: get_settings().rate_limit_recognize)
def recognize(
    request: Request,
    image: UploadFile = File(...),
    camera_id: uuid.UUID | None = Form(None),
    location: str | None = Form(None, max_length=200),
    source: Literal["mobile_camera"] = Form("mobile_camera"),
    principal: Principal = Depends(require_role("operator")),
    db: Session = Depends(get_db),
    redis=Depends(get_redis),
):
    settings = get_settings()
    location = (location or "").strip() or None
    if camera_id is None and location is None:
        raise APIError(422, "VALIDATION_ERROR", "camera_id or location is required")
    data = read_image_upload(image, settings.max_upload_bytes, settings.allowed_image_types_list)
    camera = svc.resolve_camera(db, camera_id)
    res, n_faces = svc.recognize_upload(
        db,
        image_bytes=data,
        camera=camera,
        location=location,
        created_by=principal.id,
        redis=redis,
        settings=settings,
    )
    if res.discarded:
        return svc.result_payload(res, faces_detected=n_faces)
    svc.audit_action(
        db,
        actor=principal,
        action="recognize.mobile",
        target_type="sighting",
        target_id=str(res.sighting.id),
        details={
            "status": res.sighting.status,
            "person_id": str(res.sighting.person_id) if res.sighting.person_id else None,
            "confidence": round(float(res.sighting.confidence), 3),
            "location": res.sighting.location_text,
            "deduplicated": res.deduplicated,
        },
        request=request,
    )
    db.commit()
    return svc.result_payload(res, faces_detected=n_faces)
