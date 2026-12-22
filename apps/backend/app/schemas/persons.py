"""Pydantic schemas for persons, enrollment and timelines (docs/api-spec.md)."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import PersonRole, PersonStatus

PERSON_CODE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _check_email(v: str | None) -> str | None:
    if v is None or v == "":
        return None
    if not _EMAIL_RE.match(v):
        raise ValueError("invalid email address")
    return v


class PersonCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    person_code: str = Field(pattern=PERSON_CODE_PATTERN)
    name: str = Field(min_length=1, max_length=200)
    role: PersonRole
    department: str | None = Field(None, max_length=120)
    email: str | None = Field(None, max_length=255)
    consent_recorded_at: datetime | None = None
    consent_reference: str | None = Field(None, max_length=255)

    _email = field_validator("email")(_check_email)


class PersonUpdate(BaseModel):
    """person_code is immutable: it is the recognition-engine subject key."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=200)
    role: PersonRole | None = None
    department: str | None = Field(None, max_length=120)
    email: str | None = Field(None, max_length=255)
    status: PersonStatus | None = None
    consent_recorded_at: datetime | None = None
    consent_reference: str | None = Field(None, max_length=255)

    _email = field_validator("email")(_check_email)


class LastSeen(BaseModel):
    seen_at: datetime
    camera_id: uuid.UUID | None = None
    camera_name: str | None = None
    location: str | None = None
    sighting_id: uuid.UUID
    status: str


class PersonOut(BaseModel):
    id: uuid.UUID
    person_code: str
    name: str
    role: str
    department: str | None = None
    email: str | None = None
    status: str
    consent_recorded_at: datetime | None = None
    consent_reference: str | None = None
    image_count: int = 0
    last_seen: LastSeen | None = None
    created_at: datetime
    updated_at: datetime


class LastSeenOut(BaseModel):
    person_id: uuid.UUID
    last_seen: LastSeen | None = None


class PersonImageOut(BaseModel):
    id: uuid.UUID
    original_filename: str | None = None
    width: int | None = None
    height: int | None = None
    status: str
    engine: str
    created_at: datetime
    url: str


class DuplicateIdentity(BaseModel):
    person_id: uuid.UUID
    person_code: str
    confidence: float


class EnrollFileResult(BaseModel):
    filename: str
    status: str  # enrolled | duplicate | failed | skipped_limit
    image_id: uuid.UUID | None = None
    reason: str | None = None
    possible_duplicate_identity: DuplicateIdentity | None = None


class EnrollResponse(BaseModel):
    results: list[EnrollFileResult]
    image_count: int


class ErasureOut(BaseModel):
    erased: bool = True
    images: int
    embeddings: int
    snapshots: int
    sightings: int


class TimelineItem(BaseModel):
    sighting_id: uuid.UUID
    camera_id: uuid.UUID | None = None
    camera_name: str | None = None
    location: str | None = None
    seen_at: datetime
    last_seen_at: datetime
    hit_count: int
    confidence: float
    status: str
    source: str
    snapshot_url: str | None = None
    merged_count: int = 1


class TimelineOut(BaseModel):
    person: PersonOut
    items: list[TimelineItem]
    total: int
    limit: int
    offset: int


class BulkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    root_path: str = "/enrollment"
    strict: bool = False
    consent_reference: str | None = Field(None, max_length=255)


class ReindexOut(BaseModel):
    reindexed: int
    failed: int


class BulkReport(BaseModel):
    persons_created: int
    persons_existing: int
    images_enrolled: int
    images_duplicate: int
    images_skipped_limit: int = 0
    images_failed: list[dict[str, Any]]
    possible_duplicate_identities: list[dict[str, Any]] = []
    persons: list[dict[str, Any]] = []
