"""Camera management, status and worker heartbeats.

rtsp_url may contain credentials: it is stored as given (MVP, see docs/risk-and-privacy.md), masked
for non-admins in every API response, never written to audit details or logs, and returned in full
only by the service-token internal endpoint (`worker_view`).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from fastapi import Request
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import Principal
from app.core.errors import APIError
from app.models import Camera, Sighting
from app.models.enums import ROLE_RANK, CameraKind, CameraStatus, UserRole
from app.schemas.cameras import (
    CameraCreate,
    CameraOut,
    CameraStatusOut,
    CameraUpdate,
    HeartbeatIn,
)
from app.services.persons import audit, aware

ALLOWED_SCHEMES = {"rtsp", "rtsps", "http", "https", "file"}
HEARTBEAT_STALE_SECONDS = 90  # 3x the default 15 s worker heartbeat + slack
CONFIG_KEYS = {"frame_sample_rate": (float, 0.1, 30), "min_face_size": (int, 20, 2000)}


# ---- validation -------------------------------------------------------------------------
def _within_mock_root(path: str) -> bool:
    root = PurePosixPath(get_settings().mock_video_root)
    p = PurePosixPath(path)
    if ".." in p.parts or not p.is_absolute():
        return False
    return p == root or root in p.parents


def normalize_source(url: str | None) -> str | None:
    """Validate an RTSP/HTTP/file source. Returns the cleaned value (None clears)."""
    if url is None:
        return None
    url = url.strip()
    if not url:
        return None
    if url.startswith("/"):
        if not _within_mock_root(url):
            raise APIError(422, "VALIDATION_ERROR", "File sources must be under MOCK_VIDEO_ROOT")
        return url
    parts = urlsplit(url)
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise APIError(
            422, "VALIDATION_ERROR", "rtsp_url must use rtsp, rtsps, http, https, file or be a path"
        )
    if parts.scheme.lower() == "file":
        if parts.netloc not in ("", "localhost") or not _within_mock_root(parts.path):
            raise APIError(422, "VALIDATION_ERROR", "file:// sources must be under MOCK_VIDEO_ROOT")
        return url
    if not parts.hostname:
        raise APIError(422, "VALIDATION_ERROR", "rtsp_url has no host")
    return url


def validate_config(config: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in config.items():
        if key == "loop":
            if not isinstance(value, bool):
                raise APIError(422, "VALIDATION_ERROR", "config.loop must be boolean")
            out[key] = value
        elif key in CONFIG_KEYS:
            typ, lo, hi = CONFIG_KEYS[key]
            if (
                isinstance(value, bool)
                or not isinstance(value, int | float)
                or not lo <= value <= hi
            ):
                raise APIError(
                    422, "VALIDATION_ERROR", f"config.{key} must be a number in [{lo}, {hi}]"
                )
            out[key] = typ(value)
        else:
            raise APIError(
                422,
                "VALIDATION_ERROR",
                f"Unknown config key '{key}' (allowed: loop, {', '.join(sorted(CONFIG_KEYS))})",
            )
    return out


def mask_url(url: str | None) -> str | None:
    """Hide credentials: userinfo -> ***, query string dropped (often carries tokens)."""
    if not url or url.startswith("/"):
        return url
    parts = urlsplit(url)
    netloc = parts.netloc
    if "@" in netloc:
        netloc = "***@" + netloc.rsplit("@", 1)[1]
    return urlunsplit((parts.scheme, netloc, parts.path, "***" if parts.query else "", ""))


# ---- views ------------------------------------------------------------------------------
def effective_status(cam: Camera, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    if not cam.active:
        return CameraStatus.offline.value if cam.last_heartbeat_at else CameraStatus.unknown.value
    if cam.last_heartbeat_at is None:
        return cam.status
    if now - cam.last_heartbeat_at > timedelta(seconds=HEARTBEAT_STALE_SECONDS):
        return CameraStatus.offline.value
    return cam.status


def to_out(cam: Camera, *, admin: bool) -> CameraOut:
    return CameraOut(
        id=cam.id,
        camera_code=cam.camera_code,
        name=cam.name,
        location=cam.location,
        rtsp_url=cam.rtsp_url if admin else mask_url(cam.rtsp_url),
        kind=cam.kind,
        zone=cam.zone,
        unknown_policy=cam.unknown_policy,
        active=cam.active,
        status=effective_status(cam),
        last_heartbeat_at=cam.last_heartbeat_at,
        last_frame_at=cam.last_frame_at,
        last_error=cam.last_error,
        fps=cam.fps,
        config=cam.config_json or {},
    )


def worker_view(cam: Camera) -> dict[str, Any]:
    """Unmasked view for GET /internal/cameras (service token only)."""
    return {
        "id": str(cam.id),
        "camera_code": cam.camera_code,
        "name": cam.name,
        "location": cam.location,
        "rtsp_url": cam.rtsp_url,
        "active": cam.active,
        "config": cam.config_json or {},
    }


def list_active_for_worker(db: Session) -> list[dict[str, Any]]:
    cams = db.scalars(
        select(Camera)
        .where(
            Camera.active.is_(True),
            Camera.kind == CameraKind.cctv.value,
            Camera.rtsp_url.is_not(None),
        )
        .order_by(Camera.camera_code)
    ).all()
    return [worker_view(c) for c in cams]


# ---- CRUD -------------------------------------------------------------------------------
def get_camera_or_404(db: Session, camera_id: uuid.UUID) -> Camera:
    cam = db.get(Camera, camera_id)
    if cam is None:
        raise APIError(404, "NOT_FOUND", "Camera not found")
    return cam


def list_cameras(
    db: Session, *, active: bool | None = None, kind: str | None = None, zone: str | None = None
) -> list[Camera]:
    stmt = select(Camera).order_by(Camera.name, Camera.camera_code)
    if active is not None:
        stmt = stmt.where(Camera.active.is_(active))
    if kind:
        stmt = stmt.where(Camera.kind == kind)
    if zone:
        stmt = stmt.where(Camera.zone == zone)
    return list(db.scalars(stmt).all())


def create_camera(
    db: Session, data: CameraCreate, actor: Principal | None, request: Request | None = None
) -> Camera:
    if db.scalar(
        select(Camera.id).where(func.lower(Camera.camera_code) == data.camera_code.lower())
    ):
        raise APIError(409, "CONFLICT", "A camera with this camera_code already exists")
    url = normalize_source(data.rtsp_url)
    if data.kind == CameraKind.mobile and url:
        raise APIError(422, "VALIDATION_ERROR", "Mobile cameras have no rtsp_url")
    cam = Camera(
        camera_code=data.camera_code,
        name=data.name,
        location=data.location,
        rtsp_url=url,
        kind=data.kind.value,
        zone=data.zone.value,
        unknown_policy=data.unknown_policy.value,
        active=data.active,
        config_json=validate_config(data.config),
    )
    db.add(cam)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise APIError(409, "CONFLICT", "A camera with this camera_code already exists") from None
    audit(
        db,
        actor,
        "camera.create",
        "camera",
        str(cam.id),
        {
            "camera_code": cam.camera_code,
            "kind": cam.kind,
            "zone": cam.zone,
            "unknown_policy": cam.unknown_policy,
            "active": cam.active,
            "has_url": bool(url),
        },
        request,
    )
    db.commit()
    return cam


def update_camera(
    db: Session,
    cam: Camera,
    data: CameraUpdate,
    actor: Principal | None,
    request: Request | None = None,
) -> Camera:
    changes = data.model_dump(exclude_unset=True)
    if not changes:
        return cam
    fields = sorted(changes)
    policy_change = None
    if changes.get("zone") is not None or changes.get("unknown_policy") is not None:
        if actor is not None and ROLE_RANK.get(actor.role, 0) < ROLE_RANK[UserRole.admin]:
            raise APIError(403, "FORBIDDEN", "Only admins can change zone or unknown_policy")
    if changes.get("zone") is not None:
        cam.zone = changes["zone"].value
    if changes.get("unknown_policy") is not None:
        new_policy = changes["unknown_policy"].value
        if new_policy != cam.unknown_policy:
            policy_change = {"from": cam.unknown_policy, "to": new_policy}
        cam.unknown_policy = new_policy
    if "rtsp_url" in changes:
        cam.rtsp_url = normalize_source(changes["rtsp_url"])
    if "config" in changes:
        cam.config_json = validate_config(changes["config"] or {})
    if changes.get("kind") is not None:
        cam.kind = changes["kind"].value
    for key in ("name", "location", "active"):
        if key in changes and changes[key] is not None:
            setattr(cam, key, changes[key])
    if cam.kind == CameraKind.mobile.value and cam.rtsp_url:
        db.rollback()
        raise APIError(422, "VALIDATION_ERROR", "Mobile cameras have no rtsp_url")
    if "rtsp_url" in changes:  # new source: wait for the worker to report real status
        cam.status = CameraStatus.unknown.value
    audit(
        db,
        actor,
        "camera.update",
        "camera",
        str(cam.id),
        {"camera_code": cam.camera_code, "fields": fields, "active": cam.active},
        request,
    )
    if policy_change:
        audit(
            db,
            actor,
            "camera.policy_change",
            "camera",
            str(cam.id),
            {"camera_code": cam.camera_code, "unknown_policy": policy_change, "zone": cam.zone},
            request,
        )
    db.commit()
    return cam


def delete_camera(
    db: Session, cam: Camera, actor: Principal | None, request: Request | None = None
) -> int:
    """Sightings keep `location_text`; their camera_id becomes NULL. Returns affected sightings."""
    db.execute(
        update(Sighting)
        .where(Sighting.camera_id == cam.id, Sighting.location_text.is_(None))
        .values(location_text=cam.location)
    )
    affected = db.execute(
        update(Sighting).where(Sighting.camera_id == cam.id).values(camera_id=None)
    ).rowcount
    code = cam.camera_code
    db.delete(cam)
    audit(
        db,
        actor,
        "camera.delete",
        "camera",
        str(cam.id),
        {"camera_code": code, "sightings_detached": affected or 0},
        request,
    )
    db.commit()
    return affected or 0


# ---- status / heartbeat -----------------------------------------------------------------
def camera_status_list(db: Session) -> list[CameraStatusOut]:
    now = datetime.now(UTC)
    hour_ago = now - timedelta(hours=1)
    counts = dict(
        db.execute(
            select(Sighting.camera_id, func.count())
            .where(Sighting.camera_id.is_not(None), Sighting.last_seen_at >= hour_ago)
            .group_by(Sighting.camera_id)
        ).all()
    )
    return [
        CameraStatusOut(
            id=c.id,
            camera_code=c.camera_code,
            name=c.name,
            location=c.location,
            active=c.active,
            status=effective_status(c, now),
            last_heartbeat_at=c.last_heartbeat_at,
            last_frame_at=c.last_frame_at,
            last_error=c.last_error,
            fps=c.fps,
            sightings_last_hour=counts.get(c.id, 0),
        )
        for c in list_cameras(db)
    ]


def record_heartbeat(db: Session, camera_id: uuid.UUID, hb: HeartbeatIn) -> Camera:
    """Persist a worker heartbeat (used by POST /internal/cameras/{id}/heartbeat).

    frames_processed / faces_detected are accepted but not persisted (no column; they are exported
    as Prometheus metrics by the worker).
    """
    cam = get_camera_or_404(db, camera_id)
    try:
        status = CameraStatus(hb.status).value
    except ValueError:
        status = CameraStatus.unknown.value
    cam.status = status
    cam.last_heartbeat_at = datetime.now(UTC)
    if hb.last_frame_at is not None:
        cam.last_frame_at = aware(hb.last_frame_at)
    cam.fps = hb.fps
    cam.last_error = (hb.error or None) if status != CameraStatus.online.value else None
    db.commit()
    return cam
