"""Schemas for recognize / internal ingest / review (docs/api-spec.md)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class BBoxOut(BaseModel):
    x: int
    y: int
    w: int
    h: int

    @field_validator("x", "y", "w", "h", mode="before")
    @classmethod
    def _round_floats(cls, v):
        # Workers send sub-pixel detector boxes; accept and round instead of rejecting with 422.
        return round(v) if isinstance(v, float) else v


class PersonBrief(BaseModel):
    id: uuid.UUID
    person_code: str
    name: str
    role: str
    department: str | None = None


class CandidateOut(BaseModel):
    person_id: uuid.UUID
    person_code: str | None = None
    name: str
    confidence: float


class RecognizeResult(BaseModel):
    sighting_id: uuid.UUID | None = None  # None when discarded by camera policy
    status: Literal["identified", "needs_review", "unknown", "confirmed", "rejected", "discarded"]
    display: str
    confidence: float
    person: PersonBrief | None = None
    candidates: list[CandidateOut] = Field(default_factory=list)
    bbox: BBoxOut | None = None
    camera_id: uuid.UUID | None = None
    location: str | None = None
    source: str
    deduplicated: bool = False
    faces_detected: int = 1
    seen_at: datetime | None = None
    discarded: bool = False


class CropMeta(BaseModel):
    """`meta` JSON part of POST /internal/recognize-crop."""

    camera_id: uuid.UUID
    track_id: str | None = Field(default=None, max_length=100)
    bbox: BBoxOut | None = None
    frame_ts: datetime | None = None
    frame_size: tuple[int, int] | None = None
    quality: dict | None = None
    source: Literal["cctv_rtsp"] = "cctv_rtsp"


class HeartbeatIn(BaseModel):
    status: Literal["online", "offline", "error", "connecting"]
    fps: float | None = None
    last_frame_at: datetime | None = None
    frames_processed: int | None = None
    faces_detected: int | None = None
    error: str | None = Field(default=None, max_length=2000)


class ReviewActionIn(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class ReassignIn(ReviewActionIn):
    person_id: uuid.UUID
