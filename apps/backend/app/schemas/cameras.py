"""Pydantic schemas for cameras (docs/api-spec.md)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.camera import CameraZone, UnknownPolicy
from app.models.enums import CameraKind, CameraStatus

CAMERA_CODE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"


class CameraCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    camera_code: str = Field(pattern=CAMERA_CODE_PATTERN)
    name: str = Field(min_length=1, max_length=120)
    location: str = Field(min_length=1, max_length=200)
    rtsp_url: str | None = Field(None, max_length=2000)
    kind: CameraKind = CameraKind.cctv
    zone: CameraZone = CameraZone.other
    unknown_policy: UnknownPolicy = UnknownPolicy.store
    active: bool = True
    config: dict[str, Any] = Field(default_factory=dict)


class CameraUpdate(BaseModel):
    """camera_code is immutable. rtsp_url=\"\" or null clears the URL."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=120)
    location: str | None = Field(None, min_length=1, max_length=200)
    rtsp_url: str | None = Field(None, max_length=2000)
    kind: CameraKind | None = None
    zone: CameraZone | None = None
    unknown_policy: UnknownPolicy | None = None
    active: bool | None = None
    config: dict[str, Any] | None = None


class CameraOut(BaseModel):
    id: uuid.UUID
    camera_code: str
    name: str
    location: str
    rtsp_url: str | None = None  # masked unless admin
    kind: str
    zone: str = "other"
    unknown_policy: str = "store"
    active: bool
    status: str
    last_heartbeat_at: datetime | None = None
    last_frame_at: datetime | None = None
    last_error: str | None = None
    fps: float | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class CameraStatusOut(BaseModel):
    id: uuid.UUID
    camera_code: str
    name: str
    location: str
    active: bool
    status: str  # effective: stale heartbeat => offline
    last_heartbeat_at: datetime | None = None
    last_frame_at: datetime | None = None
    last_error: str | None = None
    fps: float | None = None
    sightings_last_hour: int = 0


class HeartbeatIn(BaseModel):
    """Worker heartbeat payload (POST /internal/cameras/{id}/heartbeat)."""

    model_config = ConfigDict(extra="ignore")

    status: str = CameraStatus.online.value
    fps: float | None = Field(None, ge=0, le=1000)
    last_frame_at: datetime | None = None
    frames_processed: int | None = Field(None, ge=0)
    faces_detected: int | None = Field(None, ge=0)
    error: str | None = Field(None, max_length=2000)
