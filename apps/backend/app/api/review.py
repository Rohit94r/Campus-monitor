"""Manual verification queue: low-confidence / unknown sightings (operator)."""

from __future__ import annotations

import copy
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import Principal, get_db, require_role
from app.core.errors import APIError
from app.core.metrics import REVIEW_QUEUE_SIZE
from app.models import Person, Sighting
from app.models.enums import PersonStatus, SightingStatus
from app.models.types import utcnow
from app.schemas.common import Page, PageParams
from app.schemas.recognition import ReassignIn, ReviewActionIn
from app.schemas.sightings import ReviewItem, SightingOut
from app.services.recognize import audit_action

from .sightings import apply_filters, base_query, build_out, paged, parse_statuses

router = APIRouter()
QUEUE_STATUSES = [SightingStatus.needs_review.value, SightingStatus.unknown.value]


def _refresh_gauge(db: Session) -> int:
    n = db.execute(
        select(func.count()).select_from(Sighting).where(Sighting.status.in_(QUEUE_STATUSES))
    ).scalar_one()
    REVIEW_QUEUE_SIZE.set(n)
    return n


@router.get("/review", response_model=Page[ReviewItem], tags=["review"])
def review_queue(
    status: str | None = Query(None, description="needs_review,unknown (default both)"),
    camera_id: uuid.UUID | None = None,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    params: PageParams = Depends(),
    _: Principal = Depends(require_role("operator")),
    db: Session = Depends(get_db),
):
    statuses = parse_statuses(status) or QUEUE_STATUSES
    statuses = [s for s in statuses if s in QUEUE_STATUSES]
    if not statuses:
        raise APIError(422, "VALIDATION_ERROR", "status must be needs_review and/or unknown")
    stmt = apply_filters(base_query(), camera_id=camera_id, statuses=statuses, from_=from_, to=to)
    rows, total = paged(db, stmt, params, [Sighting.seen_at.desc(), Sighting.id])

    cand_ids: set[uuid.UUID] = set()
    for s, _p, _c in rows:
        for c in (s.bbox_json or {}).get("top_candidates", []):
            try:
                cand_ids.add(uuid.UUID(c["person_id"]))
            except (KeyError, ValueError):
                pass
    people = (
        {p.id: p for p in db.execute(select(Person).where(Person.id.in_(cand_ids))).scalars()}
        if cand_ids
        else {}
    )
    items = []
    for s, p, c in rows:
        base = build_out(s, p, c).model_dump()
        cands = []
        for tc in (s.bbox_json or {}).get("top_candidates", []):
            try:
                person = people.get(uuid.UUID(tc["person_id"]))
            except (KeyError, ValueError):
                continue
            if person is not None:
                cands.append(
                    {
                        "person_id": person.id,
                        "person_code": person.person_code,
                        "name": person.name,
                        "confidence": tc.get("confidence", 0.0),
                        "image_url": None,
                    }
                )
        items.append(ReviewItem(**base, candidates=cands))
    if len(statuses) == len(QUEUE_STATUSES) and not (camera_id or from_ or to):
        REVIEW_QUEUE_SIZE.set(total)
    return Page(items=items, total=total, limit=params.limit, offset=params.offset)


def _load_reviewable(db: Session, sighting_id: uuid.UUID, allowed: list[str]) -> Sighting:
    s = db.get(Sighting, sighting_id, with_for_update=True)
    if s is None:
        raise APIError(404, "NOT_FOUND", "Sighting not found")
    if s.status not in allowed:
        raise APIError(
            409,
            "ALREADY_REVIEWED" if s.status in ("confirmed", "rejected") else "CONFLICT",
            f"Sighting is '{s.status}'; action allowed only for {', '.join(allowed)}",
            {"status": s.status},
        )
    return s


def _mark(s: Sighting, principal: Principal, note: str | None, action: str, previous) -> None:
    bj = copy.deepcopy(s.bbox_json or {})
    bj["review"] = {
        "action": action,
        "previous_status": s.status,
        "previous_person_id": str(previous) if previous else None,
    }
    s.bbox_json = bj  # reassign: JSON columns are not mutation-tracked
    s.reviewed_by = principal.id
    s.reviewed_at = utcnow()
    s.review_note = note


def _finish(
    db: Session, request: Request, principal: Principal, s: Sighting, action: str, details: dict
) -> SightingOut:
    if s.review_note:
        details = {**details, "note": s.review_note}
    audit_action(
        db,
        actor=principal,
        action=f"review.{action}",
        target_type="sighting",
        target_id=str(s.id),
        details=details,
        request=request,
    )
    db.commit()
    _refresh_gauge(db)
    row = db.execute(base_query().where(Sighting.id == s.id)).first()
    return build_out(*row)


@router.post("/review/{sighting_id}/confirm", response_model=SightingOut, tags=["review"])
def confirm(
    sighting_id: uuid.UUID,
    request: Request,
    body: ReviewActionIn | None = None,
    principal: Principal = Depends(require_role("operator")),
    db: Session = Depends(get_db),
):
    s = _load_reviewable(db, sighting_id, [SightingStatus.needs_review.value])
    prev = s.person_id
    _mark(s, principal, body.note if body else None, "confirm", prev)
    s.status = SightingStatus.confirmed.value
    return _finish(db, request, principal, s, "confirm", {"person_id": str(prev)})


@router.post("/review/{sighting_id}/reassign", response_model=SightingOut, tags=["review"])
def reassign(
    sighting_id: uuid.UUID,
    body: ReassignIn,
    request: Request,
    principal: Principal = Depends(require_role("operator")),
    db: Session = Depends(get_db),
):
    s = _load_reviewable(
        db, sighting_id, [SightingStatus.needs_review.value, SightingStatus.unknown.value]
    )
    person = db.get(Person, body.person_id)
    if person is None or person.status != PersonStatus.active.value:
        raise APIError(404, "NOT_FOUND", "Person not found or inactive")
    prev = s.person_id
    _mark(s, principal, body.note, "reassign", prev)
    s.person_id = person.id
    s.status = SightingStatus.confirmed.value
    return _finish(
        db,
        request,
        principal,
        s,
        "reassign",
        {"from_person_id": str(prev) if prev else None, "to_person_id": str(person.id)},
    )


@router.post("/review/{sighting_id}/reject", response_model=SightingOut, tags=["review"])
def reject(
    sighting_id: uuid.UUID,
    request: Request,
    body: ReviewActionIn | None = None,
    principal: Principal = Depends(require_role("operator")),
    db: Session = Depends(get_db),
):
    s = _load_reviewable(
        db, sighting_id, [SightingStatus.needs_review.value, SightingStatus.unknown.value]
    )
    prev = s.person_id
    _mark(s, principal, body.note if body else None, "reject", prev)
    s.person_id = None
    s.status = SightingStatus.rejected.value
    return _finish(
        db, request, principal, s, "reject", {"previous_person_id": str(prev) if prev else None}
    )
