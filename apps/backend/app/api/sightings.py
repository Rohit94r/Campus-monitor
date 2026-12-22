"""Sightings list / live feed / detail (viewer)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.deps import Principal, get_db, require_role
from app.core.errors import APIError
from app.models import Camera, Person, Sighting
from app.models.enums import SightingSource, SightingStatus
from app.schemas.common import Page, PageParams
from app.schemas.sightings import LiveOut, SightingOut
from app.services.persons import escape_like

router = APIRouter()

SORTS = {
    "seen_at": Sighting.seen_at,
    "last_seen_at": Sighting.last_seen_at,
    "confidence": Sighting.confidence,
}


def build_out(s: Sighting, person: Person | None, camera: Camera | None) -> SightingOut:
    return SightingOut(
        id=s.id,
        person=(
            {
                "id": person.id,
                "person_code": person.person_code,
                "name": person.name,
                "role": person.role,
                "department": person.department,
            }
            if person is not None
            else None
        ),
        camera_id=s.camera_id,
        camera_name=camera.name if camera is not None else None,
        location=s.location_text or (camera.location if camera is not None else None),
        source=s.source,
        status=s.status,
        seen_at=s.seen_at,
        last_seen_at=s.last_seen_at,
        hit_count=s.hit_count,
        confidence=round(float(s.confidence), 4),
        engine=s.engine,
        snapshot_url=f"/api/v1/snapshots/{s.id}" if s.snapshot_path else None,
        track_id=s.track_id,
        reviewed_by=s.reviewed_by,
        reviewed_at=s.reviewed_at,
        review_note=s.review_note,
        bbox=s.bbox_json,
    )


def base_query():
    return (
        select(Sighting, Person, Camera)
        .outerjoin(Person, Person.id == Sighting.person_id)
        .outerjoin(Camera, Camera.id == Sighting.camera_id)
    )


def parse_statuses(value: str | None) -> list[str] | None:
    if not value:
        return None
    parts = [p.strip() for p in value.split(",") if p.strip()]
    bad = [p for p in parts if p not in {s.value for s in SightingStatus}]
    if bad:
        raise APIError(422, "VALIDATION_ERROR", f"invalid status: {', '.join(bad)}")
    return parts


def apply_filters(
    stmt,
    *,
    person_id=None,
    role=None,
    camera_id=None,
    source=None,
    statuses=None,
    from_=None,
    to=None,
    min_confidence=None,
    max_confidence=None,
    q=None,
):
    if person_id:
        stmt = stmt.where(Sighting.person_id == person_id)
    if role:
        stmt = stmt.where(Person.role == role)
    if camera_id:
        stmt = stmt.where(Sighting.camera_id == camera_id)
    if source:
        stmt = stmt.where(Sighting.source == source)
    if statuses:
        stmt = stmt.where(Sighting.status.in_(statuses))
    if from_:
        stmt = stmt.where(Sighting.last_seen_at >= from_)
    if to:
        stmt = stmt.where(Sighting.seen_at <= to)
    if min_confidence is not None:
        stmt = stmt.where(Sighting.confidence >= min_confidence)
    if max_confidence is not None:
        stmt = stmt.where(Sighting.confidence <= max_confidence)
    if q:
        like = f"%{escape_like(q.strip().lower())}%"
        stmt = stmt.where(
            or_(
                func.lower(Person.name).like(like, escape="\\"),
                func.lower(Person.person_code).like(like, escape="\\"),
                func.lower(Sighting.location_text).like(like, escape="\\"),
                func.lower(Camera.name).like(like, escape="\\"),
            )
        )
    return stmt


def paged(db: Session, stmt, params: PageParams, order) -> tuple[list, int]:
    total = db.execute(
        select(func.count()).select_from(stmt.order_by(None).subquery())
    ).scalar_one()
    rows = db.execute(stmt.order_by(*order).limit(params.limit).offset(params.offset)).all()
    return rows, total


@router.get("/sightings/live", response_model=LiveOut, tags=["sightings"])
def live_sightings(
    since: datetime | None = None,
    limit: int = Query(50, ge=1, le=200),
    _: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    """Polling feed: sightings with last_seen_at > since (so dedup updates resurface)."""
    server_time = datetime.now(UTC)
    stmt = base_query().where(Sighting.status != SightingStatus.rejected.value)
    if since is not None:
        stmt = stmt.where(Sighting.last_seen_at > since)
    rows = db.execute(stmt.order_by(Sighting.last_seen_at.desc()).limit(limit)).all()
    return LiveOut(items=[build_out(*r) for r in rows], server_time=server_time)


@router.get("/sightings", response_model=Page[SightingOut], tags=["sightings"])
def list_sightings(
    person_id: uuid.UUID | None = None,
    role: str | None = Query(None, pattern="^(student|teacher)$"),
    camera_id: uuid.UUID | None = None,
    source: SightingSource | None = None,
    status: str | None = Query(None, description="comma separated statuses"),
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    min_confidence: float | None = Query(None, ge=0, le=1),
    max_confidence: float | None = Query(None, ge=0, le=1),
    q: str | None = Query(None, max_length=100),
    sort: str = Query("seen_at:desc", pattern="^(seen_at|last_seen_at|confidence):(asc|desc)$"),
    params: PageParams = Depends(),
    _: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    stmt = apply_filters(
        base_query(),
        person_id=person_id,
        role=role,
        camera_id=camera_id,
        source=source.value if source else None,
        statuses=parse_statuses(status),
        from_=from_,
        to=to,
        min_confidence=min_confidence,
        max_confidence=max_confidence,
        q=q,
    )
    field, direction = sort.split(":")
    col = SORTS[field]
    order = [col.asc() if direction == "asc" else col.desc(), Sighting.id]
    rows, total = paged(db, stmt, params, order)
    return Page(
        items=[build_out(*r) for r in rows], total=total, limit=params.limit, offset=params.offset
    )


@router.get("/sightings/{sighting_id}", response_model=SightingOut, tags=["sightings"])
def get_sighting(
    sighting_id: uuid.UUID,
    _: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    row = db.execute(base_query().where(Sighting.id == sighting_id)).first()
    if row is None:
        raise APIError(404, "NOT_FOUND", "Sighting not found")
    return build_out(*row)
