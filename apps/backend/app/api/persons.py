"""Persons API: CRUD, search, images, last-seen, movement timeline (docs/api-spec.md)."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import Principal, get_db, require_role
from app.core.errors import APIError
from app.models import PersonImage
from app.schemas.common import Page, PageParams
from app.schemas.persons import (
    ErasureOut,
    LastSeenOut,
    PersonCreate,
    PersonImageOut,
    PersonOut,
    PersonUpdate,
    TimelineOut,
)
from app.services import enrollment as enrollment_svc
from app.services import persons as svc
from app.services.audit import log_view

router = APIRouter(tags=["persons"])


@router.get("/persons", response_model=Page[PersonOut])
def list_persons(
    q: str | None = Query(None, max_length=100),
    role: str | None = Query(None, pattern="^(student|teacher)$"),
    department: str | None = Query(None, max_length=120),
    status: str | None = Query(None, pattern="^(active|inactive)$"),
    params: PageParams = Depends(),
    db: Session = Depends(get_db),
    _: Principal = Depends(require_role("viewer")),
):
    items, total = svc.list_persons(
        db,
        q=q,
        role=role,
        department=department,
        status=status,
        limit=params.limit,
        offset=params.offset,
    )
    return Page[PersonOut](items=items, total=total, limit=params.limit, offset=params.offset)


@router.post("/persons", response_model=PersonOut, status_code=201)
def create_person(
    body: PersonCreate,
    request: Request,
    db: Session = Depends(get_db),
    actor: Principal = Depends(require_role("operator")),
):
    person = svc.create_person(db, body, actor, request)
    return svc.build_out(db, person)


@router.get("/persons/{person_id}", response_model=PersonOut)
def get_person(
    person_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: Principal = Depends(require_role("viewer")),
):
    return svc.build_out(db, svc.get_person_or_404(db, person_id))


@router.patch("/persons/{person_id}", response_model=PersonOut)
def update_person(
    person_id: uuid.UUID,
    body: PersonUpdate,
    request: Request,
    db: Session = Depends(get_db),
    actor: Principal = Depends(require_role("operator")),
):
    person = svc.update_person(db, svc.get_person_or_404(db, person_id), body, actor, request)
    return svc.build_out(db, person)


@router.delete("/persons/{person_id}", response_model=ErasureOut)
def erase_person(
    person_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    actor: Principal = Depends(require_role("admin")),
):
    """Right to erasure: removes engine subject, embeddings, images, snapshots, sightings."""
    return ErasureOut(**svc.erase_person(db, person_id, actor, request))


@router.get("/persons/{person_id}/images", response_model=list[PersonImageOut])
def list_images(
    person_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: Principal = Depends(require_role("viewer")),
):
    svc.get_person_or_404(db, person_id)
    rows = db.scalars(
        select(PersonImage)
        .where(PersonImage.person_id == person_id)
        .order_by(PersonImage.created_at, PersonImage.id)
    ).all()
    return [
        PersonImageOut(
            id=i.id,
            original_filename=i.original_filename,
            width=i.width,
            height=i.height,
            status=i.status,
            engine=i.engine,
            created_at=i.created_at,
            url=f"/api/v1/persons/{person_id}/images/{i.id}/file",
        )
        for i in rows
    ]


@router.get("/persons/{person_id}/images/{image_id}/file")
def image_file(
    person_id: uuid.UUID,
    image_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_role("viewer")),
):
    image = db.get(PersonImage, image_id)
    if image is None or image.person_id != person_id:
        raise APIError(404, "NOT_FOUND", "Image not found")
    try:
        data = svc.get_store().get(image.storage_key)
    except (FileNotFoundError, KeyError):
        raise APIError(404, "NOT_FOUND", "Image file is missing from storage") from None
    media = "image/png" if image.storage_key.endswith(".png") else "image/jpeg"
    log_view(
        db,
        actor=principal,
        action="person.image.view",
        target_type="person_image",
        target_id=str(image_id),
        request=request,
    )
    return Response(
        data,
        media_type=media,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.delete("/persons/{person_id}/images/{image_id}", status_code=204)
def delete_image(
    person_id: uuid.UUID,
    image_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    actor: Principal = Depends(require_role("operator")),
):
    person = svc.get_person_or_404(db, person_id)
    enrollment_svc.delete_image(db, person, image_id, actor, request)
    return Response(status_code=204)


@router.get("/persons/{person_id}/last-seen", response_model=LastSeenOut)
def last_seen(
    person_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: Principal = Depends(require_role("viewer")),
):
    svc.get_person_or_404(db, person_id)
    return LastSeenOut(
        person_id=person_id, last_seen=svc.last_seen_map(db, [person_id]).get(person_id)
    )


@router.get("/persons/{person_id}/timeline", response_model=TimelineOut)
def timeline(
    person_id: uuid.UUID,
    request: Request,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    camera_id: uuid.UUID | None = None,
    include_review: bool = False,
    collapse: bool = True,
    gap_seconds: int = Query(svc.DEFAULT_COLLAPSE_GAP_SECONDS, ge=0, le=86400),
    params: PageParams = Depends(),
    db: Session = Depends(get_db),
    actor: Principal = Depends(require_role("viewer")),
):
    """Movement timeline, newest first. Consecutive hits on the same camera closer than
    `gap_seconds` are collapsed into one visit (`collapse=false` returns raw sightings)."""
    if from_ and to and svc.aware(from_) > svc.aware(to):
        raise APIError(422, "VALIDATION_ERROR", "'from' must be before 'to'")
    person = svc.get_person_or_404(db, person_id)
    items, total = svc.person_timeline(
        db,
        person,
        start=from_,
        end=to,
        camera_id=camera_id,
        include_review=include_review,
        collapse=collapse,
        gap_seconds=gap_seconds,
        limit=params.limit,
        offset=params.offset,
    )
    svc.audit(
        db,
        actor,
        "person.view_timeline",
        "person",
        str(person.id),
        {"person_code": person.person_code, "total": total},
        request,
    )
    db.commit()
    return TimelineOut(
        person=svc.build_out(db, person),
        items=items,
        total=total,
        limit=params.limit,
        offset=params.offset,
    )
