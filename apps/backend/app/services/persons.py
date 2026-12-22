"""Person management: CRUD, search, last-seen, movement timeline, right-to-erasure.

Engine and storage are reached through `get_engine_()` / `get_store()` so tests (and callers) can
substitute fakes; both are looked up lazily so this module imports without engine dependencies.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Request
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import Principal
from app.core.errors import APIError
from app.core.logging import get_logger
from app.models import (
    Camera,
    FaceEmbedding,
    Person,
    PersonImage,
    RecognitionEventRaw,
    Sighting,
)
from app.models.enums import ImageStatus, SightingStatus
from app.recognition.base import EngineError, RecognitionEngine
from app.schemas.persons import (
    LastSeen,
    PersonCreate,
    PersonOut,
    PersonUpdate,
    TimelineItem,
)
from app.services.audit import log_action

log = get_logger(__name__)

MAX_IMAGES_PER_PERSON = 5
MAX_TIMELINE_ROWS = 5000
DEFAULT_COLLAPSE_GAP_SECONDS = 300
TRUSTED_STATUSES = (SightingStatus.identified.value, SightingStatus.confirmed.value)


# ---- late-bound collaborators (monkeypatched in tests) -------------------------------------
def get_engine_() -> RecognitionEngine:
    from app.recognition import get_engine

    return get_engine(get_settings())


def get_store():
    from app.services.storage import get_storage

    return get_storage(get_settings())


def audit(
    db: Session,
    actor: Principal | None,
    action: str,
    target_type: str | None = None,
    target_id: str | None = None,
    details: dict[str, Any] | None = None,
    request: Request | None = None,
) -> None:
    """Thin wrapper over app.services.audit.log_action (caller commits)."""
    log_action(
        db,
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=target_id,
        details=details,
        request=request,
    )


# ---- helpers ----------------------------------------------------------------------------
def aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def get_person_or_404(db: Session, person_id: uuid.UUID) -> Person:
    person = db.get(Person, person_id)
    if person is None:
        raise APIError(404, "NOT_FOUND", "Person not found")
    return person


def get_person_by_code(db: Session, code: str) -> Person | None:
    return db.scalar(select(Person).where(func.lower(Person.person_code) == code.lower()))


def image_counts(db: Session, person_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, int]:
    ids = list(person_ids)
    if not ids:
        return {}
    rows = db.execute(
        select(PersonImage.person_id, func.count())
        .where(PersonImage.person_id.in_(ids), PersonImage.status == ImageStatus.enrolled.value)
        .group_by(PersonImage.person_id)
    ).all()
    return {pid: n for pid, n in rows}


def last_seen_map(db: Session, person_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, LastSeen]:
    """Latest trusted (identified/confirmed) sighting per person, with camera/location."""
    ids = list(person_ids)
    if not ids:
        return {}
    rn = (
        func.row_number()
        .over(partition_by=Sighting.person_id, order_by=Sighting.last_seen_at.desc())
        .label("rn")
    )
    ranked = (
        select(Sighting.id.label("sid"), rn)
        .where(Sighting.person_id.in_(ids), Sighting.status.in_(TRUSTED_STATUSES))
        .subquery()
    )
    rows = db.execute(
        select(Sighting, Camera)
        .join(ranked, ranked.c.sid == Sighting.id)
        .outerjoin(Camera, Camera.id == Sighting.camera_id)
        .where(ranked.c.rn == 1)
    ).all()
    out: dict[uuid.UUID, LastSeen] = {}
    for s, cam in rows:
        out[s.person_id] = LastSeen(
            seen_at=s.last_seen_at,
            camera_id=s.camera_id,
            camera_name=cam.name if cam else None,
            location=s.location_text or (cam.location if cam else None),
            sighting_id=s.id,
            status=s.status,
        )
    return out


def build_outs(db: Session, persons: list[Person]) -> list[PersonOut]:
    ids = [p.id for p in persons]
    counts = image_counts(db, ids)
    seen = last_seen_map(db, ids)
    return [
        PersonOut(
            id=p.id,
            person_code=p.person_code,
            name=p.name,
            role=p.role,
            department=p.department,
            email=p.email,
            status=p.status,
            consent_recorded_at=p.consent_recorded_at,
            consent_reference=p.consent_reference,
            image_count=counts.get(p.id, 0),
            last_seen=seen.get(p.id),
            created_at=p.created_at,
            updated_at=p.updated_at,
        )
        for p in persons
    ]


def build_out(db: Session, person: Person) -> PersonOut:
    return build_outs(db, [person])[0]


# ---- CRUD -------------------------------------------------------------------------------
def list_persons(
    db: Session,
    *,
    q: str | None = None,
    role: str | None = None,
    department: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[PersonOut], int]:
    stmt = select(Person)
    if q and q.strip():
        like = f"%{escape_like(q.strip().lower())}%"
        stmt = stmt.where(
            or_(
                func.lower(Person.name).like(like, escape="\\"),
                func.lower(Person.person_code).like(like, escape="\\"),
            )
        )
    if role:
        stmt = stmt.where(Person.role == role)
    if department:
        stmt = stmt.where(func.lower(Person.department) == department.strip().lower())
    if status:
        stmt = stmt.where(Person.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(func.lower(Person.name), Person.person_code).limit(limit).offset(offset)
    ).all()
    return build_outs(db, list(rows)), total


def create_person(
    db: Session, data: PersonCreate, actor: Principal | None, request: Request | None = None
) -> Person:
    existing = get_person_by_code(db, data.person_code)
    if existing is not None:
        raise APIError(
            409,
            "DUPLICATE_PERSON_CODE",
            "A person with this person_code already exists",
            {"existing_id": str(existing.id)},
        )
    consent_at = aware(data.consent_recorded_at)
    if consent_at is None and data.consent_reference and data.consent_reference.strip():
        consent_at = datetime.now(UTC)
    if get_settings().require_consent and consent_at is None:
        raise APIError(
            422,
            "CONSENT_REQUIRED",
            "Consent must be recorded (consent_recorded_at or consent_reference) before a person can be created",
        )
    person = Person(
        person_code=data.person_code,
        name=data.name,
        role=data.role.value,
        department=data.department or None,
        email=data.email or None,
        consent_recorded_at=consent_at,
        consent_reference=data.consent_reference or None,
        created_by=actor.id if actor else None,
    )
    db.add(person)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = get_person_by_code(db, data.person_code)
        raise APIError(
            409,
            "DUPLICATE_PERSON_CODE",
            "A person with this person_code already exists",
            {"existing_id": str(existing.id) if existing else None},
        ) from None
    audit(
        db,
        actor,
        "person.create",
        "person",
        str(person.id),
        {"person_code": person.person_code, "role": person.role},
        request,
    )
    db.commit()
    return person


def update_person(
    db: Session,
    person: Person,
    data: PersonUpdate,
    actor: Principal | None,
    request: Request | None = None,
) -> Person:
    changes = data.model_dump(exclude_unset=True)
    if not changes:
        return person
    for key, value in changes.items():
        if key in ("role", "status") and value is not None:
            value = value.value if hasattr(value, "value") else value
        if key == "consent_recorded_at":
            value = aware(value)
        if key in ("department", "email", "consent_reference") and value == "":
            value = None
        if key in ("name", "role", "status") and value is None:
            continue  # NOT NULL columns: null means "unchanged"
        setattr(person, key, value)
    details: dict[str, Any] = {"person_code": person.person_code, "fields": sorted(changes)}
    if "status" in changes:
        details["status"] = person.status
    audit(db, actor, "person.update", "person", str(person.id), details, request)
    db.commit()
    return person


def erase_person(
    db: Session,
    person_id: uuid.UUID,
    actor: Principal | None,
    request: Request | None = None,
    *,
    delete_snapshots: bool = True,
) -> dict[str, int]:
    """Right to erasure: engine subject, embeddings, enrollment images, snapshots, sightings,
    raw events, then the person row. The audit entry keeps only person_code and counts.

    Candidate lists (`top_candidates` on other sightings, `candidates` in raw event payloads) are
    scrubbed of this person's id/code so no identifier survives the erasure.
    """
    person = get_person_or_404(db, person_id)
    code = person.person_code
    store = get_store()
    # Count vectors BEFORE the engine deletes them (the sface engine owns that table's rows).
    emb_count = (
        db.scalar(
            select(func.count())
            .select_from(FaceEmbedding)
            .where(FaceEmbedding.person_id == person.id)
        )
        or 0
    )
    # 1. Engine first (it may use its own DB session): fail loudly if the engine is unreachable,
    #    otherwise biometric data would silently remain in the recognition store.
    try:
        get_engine_().delete_subject(code)
    except EngineError as exc:
        raise APIError(
            503, "ENGINE_UNAVAILABLE", f"Engine could not delete subject: {exc}"
        ) from exc

    images = db.scalars(select(PersonImage).where(PersonImage.person_id == person.id)).all()
    sightings = db.execute(
        select(Sighting.id, Sighting.snapshot_path).where(Sighting.person_id == person.id)
    ).all()
    sighting_ids = [s.id for s in sightings]
    raw_keys = []
    if sighting_ids:
        raw_keys = [
            k
            for (k,) in db.execute(
                select(RecognitionEventRaw.image_key).where(
                    RecognitionEventRaw.sighting_id.in_(sighting_ids),
                    RecognitionEventRaw.image_key.is_not(None),
                )
            )
        ]

    # 2. Objects in storage (idempotent deletes).
    for img in images:
        store.delete(img.storage_key)
    store.delete_prefix(f"enrollment/{person.id}/")
    snapshot_count = 0
    if delete_snapshots:
        for s in sightings:
            if s.snapshot_path:
                store.delete(s.snapshot_path)
                snapshot_count += 1
                if s.snapshot_path.startswith("snapshots/"):  # optional full frame
                    store.delete("frames/" + s.snapshot_path[len("snapshots/") :])
        for k in raw_keys:
            store.delete(k)

    # 3. Rows, FK-safe order.
    db.execute(delete(FaceEmbedding).where(FaceEmbedding.person_id == person.id))
    db.execute(delete(PersonImage).where(PersonImage.person_id == person.id))
    if sighting_ids:
        db.execute(
            delete(RecognitionEventRaw).where(RecognitionEventRaw.sighting_id.in_(sighting_ids))
        )
        db.execute(delete(Sighting).where(Sighting.person_id == person.id))
    scrubbed = _scrub_candidates(db, person.id, code)
    db.delete(person)
    result = {
        "images": len(images),
        "embeddings": emb_count,
        "snapshots": snapshot_count,
        "sightings": len(sighting_ids),
    }
    audit(
        db,
        actor,
        "person.erase",
        "person",
        str(person_id),
        {
            "person_code": code,
            "images": result["images"],
            "face_vectors": emb_count,
            "snapshots": result["snapshots"],
            "sightings": result["sightings"],
            "candidate_refs_scrubbed": scrubbed,
        },
        request,
    )
    db.commit()
    log.info("person_erased", person_code=code, **result)
    return result


def _drop_candidates(items, pid: str, code: str):
    kept = [c for c in items if not (c.get("person_id") == pid or c.get("person_code") == code)]
    return kept if len(kept) != len(items) else None


def _scrub_candidates(db: Session, person_id: uuid.UUID, code: str) -> int:
    """Remove the person from candidate lists in other rows. Portable (python-side JSON edit)."""
    pid = str(person_id)
    n = 0
    needles = (pid, code)
    for ev in db.scalars(
        select(RecognitionEventRaw).where(RecognitionEventRaw.payload.is_not(None))
    ):
        payload = ev.payload or {}
        cands = payload.get("candidates")
        if not isinstance(cands, list) or not any(n_ in str(cands) for n_ in needles):
            continue
        kept = _drop_candidates(cands, pid, code)
        if kept is not None:
            ev.payload = {**payload, "candidates": kept}
            n += 1
    for s in db.scalars(select(Sighting).where(Sighting.bbox_json.is_not(None))):
        bj = s.bbox_json or {}
        cands = bj.get("top_candidates")
        if not isinstance(cands, list) or not any(n_ in str(cands) for n_ in needles):
            continue
        kept = _drop_candidates(cands, pid, code)
        if kept is not None:
            s.bbox_json = {**bj, "top_candidates": kept}
            n += 1
    return n


# ---- timeline ---------------------------------------------------------------------------
def _group_key(item: dict[str, Any]):
    return item["camera_id"] if item["camera_id"] is not None else ("loc", item["location"])


def collapse_items(items_asc: list[dict[str, Any]], gap_seconds: int) -> list[dict[str, Any]]:
    """Merge consecutive same-camera items when the gap between them is <= gap_seconds.

    `items_asc` is sorted by seen_at ascending. Merged item: earliest seen_at, latest last_seen_at,
    summed hit_count, best confidence (and that item's sighting id / snapshot / status).
    """
    out: list[dict[str, Any]] = []
    gap = timedelta(seconds=gap_seconds)
    for it in items_asc:
        prev = out[-1] if out else None
        if (
            prev is not None
            and _group_key(prev) == _group_key(it)
            and it["seen_at"] - prev["last_seen_at"] <= gap
        ):
            prev["last_seen_at"] = max(prev["last_seen_at"], it["last_seen_at"])
            prev["hit_count"] += it["hit_count"]
            prev["merged_count"] += 1
            if it["confidence"] > prev["confidence"]:
                for k in ("sighting_id", "confidence", "status", "snapshot_url", "source"):
                    prev[k] = it[k]
            continue
        out.append(dict(it, merged_count=1))
    return out


def person_timeline(
    db: Session,
    person: Person,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    camera_id: uuid.UUID | None = None,
    include_review: bool = False,
    collapse: bool = True,
    gap_seconds: int = DEFAULT_COLLAPSE_GAP_SECONDS,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[TimelineItem], int]:
    statuses = list(TRUSTED_STATUSES)
    if include_review:
        statuses.append(SightingStatus.needs_review.value)
    stmt = (
        select(Sighting, Camera)
        .outerjoin(Camera, Camera.id == Sighting.camera_id)
        .where(Sighting.person_id == person.id, Sighting.status.in_(statuses))
    )
    if start:
        stmt = stmt.where(Sighting.last_seen_at >= aware(start))
    if end:
        stmt = stmt.where(Sighting.seen_at <= aware(end))
    if camera_id:
        stmt = stmt.where(Sighting.camera_id == camera_id)
    rows = db.execute(stmt.order_by(Sighting.seen_at.desc()).limit(MAX_TIMELINE_ROWS)).all()
    items = [
        {
            "sighting_id": s.id,
            "camera_id": s.camera_id,
            "camera_name": cam.name if cam else None,
            "location": s.location_text or (cam.location if cam else None),
            "seen_at": s.seen_at,
            "last_seen_at": s.last_seen_at,
            "hit_count": s.hit_count,
            "confidence": s.confidence,
            "status": s.status,
            "source": s.source,
            "snapshot_url": f"/api/v1/snapshots/{s.id}" if s.snapshot_path else None,
            "merged_count": 1,
        }
        for s, cam in rows
    ]
    items.sort(key=lambda i: i["seen_at"])
    if collapse:
        items = collapse_items(items, gap_seconds)
    items.reverse()  # newest first
    total = len(items)
    page = items[offset : offset + limit]
    return [TimelineItem(**i) for i in page], total
