"""Sighting list / live / review schemas (docs/api-spec.md)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.recognition import PersonBrief


class SightingOut(BaseModel):
    id: uuid.UUID
    person: PersonBrief | None = None
    camera_id: uuid.UUID | None = None
    camera_name: str | None = None
    location: str | None = None
    source: str
    status: str
    seen_at: datetime
    last_seen_at: datetime
    hit_count: int
    confidence: float
    engine: str
    snapshot_url: str | None = None
    track_id: str | None = None
    reviewed_by: uuid.UUID | None = None
    reviewed_at: datetime | None = None
    review_note: str | None = None
    bbox: dict | None = None


class LiveOut(BaseModel):
    items: list[SightingOut]
    server_time: datetime


class ReviewCandidate(BaseModel):
    person_id: uuid.UUID
    person_code: str
    name: str
    confidence: float
    image_url: str | None = None


class ReviewItem(SightingOut):
    candidates: list[ReviewCandidate] = Field(default_factory=list)
