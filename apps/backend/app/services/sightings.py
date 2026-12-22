"""Single write path for sightings (docs/contracts.md s10): decision + dedup + storage + raw event.

Used by POST /recognize and POST /internal/recognize-crop. The caller owns request validation and
engine invocation; this module owns persistence. It commits the session.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.metrics import (
    FACES_DISCARDED,
    RECOGNITION_LATENCY,
    RECOGNITIONS,
    SIGHTINGS_DEDUPLICATED,
)
from app.models import Camera, Person, RecognitionEventRaw, Sighting
from app.models.enums import PersonStatus, SightingStatus
from app.recognition.base import BBox, Candidate
from app.services import dedup
from app.services.decision import Decision, ScoredCandidate, decide
from app.services.storage import frame_key, get_storage, raw_key, snapshot_key

log = get_logger(__name__)


@dataclass
class EngineResult:
    """What the engine said about ONE face."""

    engine: str
    candidates: list[Candidate]
    latency_ms: float = 0.0
    faces_detected: int = 1
    det_score: float | None = None


@dataclass
class SightingResult:
    sighting: Sighting | None  # None when the face was discarded (camera unknown_policy=discard)
    decision: Decision
    deduplicated: bool
    person: Person | None
    candidates: list[dict[str, Any]] = field(default_factory=list)  # enriched, for the API
    event_id: uuid.UUID | None = None
    discarded: bool = False
    camera_id: uuid.UUID | None = None


def resolve_candidates(
    db: Session, candidates: list[Candidate]
) -> list[tuple[ScoredCandidate, Person]]:
    """Map engine subject keys to ACTIVE persons; unknown/inactive subjects are dropped."""
    if not candidates:
        return []
    codes = {c.subject_key for c in candidates}
    persons = {
        p.person_code: p
        for p in db.execute(
            select(Person).where(
                Person.person_code.in_(codes), Person.status == PersonStatus.active.value
            )
        ).scalars()
    }
    out = []
    for c in candidates:
        p = persons.get(c.subject_key)
        if p is not None:
            out.append(
                (
                    ScoredCandidate(p.id, c.confidence, c.native_score, p.person_code),
                    p,
                )
            )
    return out


def _bbox_json(
    bbox: BBox | dict | None,
    decision: Decision,
    scored: list[ScoredCandidate],
    quality: dict | None,
    frame_size: tuple[int, int] | None,
) -> dict:
    d: dict[str, Any] = {}
    if isinstance(bbox, BBox):
        d.update(x=bbox.x, y=bbox.y, w=bbox.w, h=bbox.h)
    elif isinstance(bbox, dict):
        d.update({k: bbox[k] for k in ("x", "y", "w", "h") if k in bbox})
    if frame_size:
        d["frame_w"], d["frame_h"] = int(frame_size[0]), int(frame_size[1])
    d["top_candidates"] = [
        {"person_id": str(c.person_id), "confidence": round(c.confidence, 4)} for c in scored
    ]
    if quality:
        d["quality"] = quality
    return d


def record_recognition(
    db: Session,
    *,
    engine_result: EngineResult,
    camera: Camera | None,
    source: str,
    track_id: str | None,
    frame_ts: datetime | None,
    crop_bytes: bytes | None,
    bbox: BBox | dict | None,
    quality: dict | None = None,
    location: str | None = None,
    frame_size: tuple[int, int] | None = None,
    frame_bytes: bytes | None = None,
    created_by: uuid.UUID | None = None,
    redis=None,
    settings: Settings | None = None,
    now: datetime | None = None,
    policy_camera: Camera | None = None,
) -> SightingResult:
    settings = settings or get_settings()
    now = now or datetime.now(UTC)
    ts = dedup.clamp_ts(frame_ts, now)
    match_t, unknown_t = settings.thresholds_for(engine_result.engine)

    resolved = resolve_candidates(db, engine_result.candidates)
    scored = [sc for sc, _ in resolved]
    persons = {p.id: p for _, p in resolved}
    decision = decide(scored, match_t, unknown_t)
    pc = policy_camera or camera
    if (
        pc is not None
        and pc.unknown_policy == "discard"
        and decision.status != SightingStatus.identified.value
    ):
        # Privacy policy: store NOTHING about this face (no snapshot, sighting, raw event).
        FACES_DISCARDED.labels(str(pc.id)).inc()
        log.info("face_discarded", camera_id=str(pc.id), decision=decision.status)
        return SightingResult(None, decision, False, None, [], None, True, pc.id)
    # unknown decisions keep best candidate only in bbox_json.top_candidates (audit), person None
    place = camera.location if camera is not None else (location or None)
    camera_id = camera.id if camera is not None else None

    existing, dkey = dedup.find_existing(
        db,
        redis,
        person_id=decision.person_id,
        camera_id=camera_id,
        location=place,
        track_id=track_id,
        frame_ts=ts,
        window_seconds=settings.dedup_window_seconds,
    )
    if (
        existing is not None
        and decision.status != SightingStatus.identified.value
        and existing.status == SightingStatus.identified.value
    ):
        # A low-confidence look-alike must never be folded into (and so hidden behind) an
        # existing high-confidence identified sighting of that person; keep it as its own
        # needs_review item.
        existing = None
    bj = _bbox_json(bbox, decision, scored, quality, frame_size)
    storage = None
    deduplicated = existing is not None

    if existing is not None:
        sighting = existing
        sighting.hit_count = (sighting.hit_count or 1) + 1
        if ts > sighting.last_seen_at:
            sighting.last_seen_at = ts
        if dedup.RANK[decision.status] > dedup.RANK.get(sighting.status, 0):
            sighting.status = decision.status  # needs_review -> identified upgrade
        if decision.confidence > (sighting.confidence or 0.0):
            sighting.confidence = decision.confidence
            sighting.native_score = scored[0].native_score if scored else None
            sighting.engine = engine_result.engine
            old = sighting.bbox_json or {}
            if "review" in old:
                bj["review"] = old["review"]
            sighting.bbox_json = bj
            if crop_bytes:
                storage = storage or _safe_storage(settings)
                sighting.snapshot_path = (
                    _put(storage, snapshot_key(sighting.id, sighting.seen_at), crop_bytes)
                    or sighting.snapshot_path
                )
        SIGHTINGS_DEDUPLICATED.inc()
    else:
        sid = uuid.uuid4()
        snapshot = None
        if crop_bytes:
            storage = _safe_storage(settings)
            snapshot = _put(storage, snapshot_key(sid, ts), crop_bytes)
        if frame_bytes and settings.store_full_frame:
            storage = storage or _safe_storage(settings)
            _put(storage, frame_key(sid, ts), frame_bytes)
        sighting = Sighting(
            id=sid,
            person_id=decision.person_id,
            camera_id=camera_id,
            location_text=place,
            source=source,
            status=decision.status,
            seen_at=ts,
            last_seen_at=ts,
            hit_count=1,
            confidence=decision.confidence,
            native_score=scored[0].native_score if scored else None,
            engine=engine_result.engine,
            snapshot_path=snapshot,
            bbox_json=bj,
            track_id=track_id,
            created_by=created_by,
        )
        db.add(sighting)
        db.flush()

    if dkey is not None:
        dedup.remember(redis, dkey, sighting.id, settings.dedup_window_seconds)

    event = RecognitionEventRaw(
        sighting_id=sighting.id,
        camera_id=camera_id,
        source=source,
        engine=engine_result.engine,
        received_at=now,
        payload={
            "native_score": scored[0].native_score if scored else None,
            "candidates": [
                {
                    "person_id": str(c.person_id),
                    "person_code": c.person_code,
                    "confidence": round(c.confidence, 4),
                    "native_score": round(c.native_score, 4),
                }
                for c in scored
            ],
            "thresholds": {"match": match_t, "unknown": unknown_t},
            "decision": decision.status,
            "confidence": round(decision.confidence, 4),
            "deduplicated": deduplicated,
            "latency_ms": round(engine_result.latency_ms, 1),
            "track_id": track_id,
            "quality": quality or {},
            "faces_detected": engine_result.faces_detected,
        },
    )
    if crop_bytes and settings.store_raw_images:
        storage = storage or _safe_storage(settings)
        event.id = uuid.uuid4()
        event.image_key = _put(storage, raw_key(event.id, ts), crop_bytes)
    db.add(event)
    db.commit()

    RECOGNITIONS.labels(decision.status, source, engine_result.engine).inc()
    RECOGNITION_LATENCY.labels(engine_result.engine).observe(engine_result.latency_ms / 1000.0)

    person = persons.get(sighting.person_id) if sighting.person_id else None
    if sighting.person_id and person is None:
        person = db.get(Person, sighting.person_id)
    enriched = [
        {
            "person_id": c.person_id,
            "person_code": c.person_code,
            "name": persons[c.person_id].name,
            "confidence": c.confidence,
        }
        for c in scored
    ]
    return SightingResult(sighting, decision, deduplicated, person, enriched, event.id)


def _safe_storage(settings: Settings):
    try:
        return get_storage(settings)
    except Exception as exc:
        log.error("storage_unavailable", error=str(exc))
        return None


def _put(storage, key: str, data: bytes) -> str | None:
    """Snapshot persistence must never lose the sighting itself."""
    if storage is None:
        return None
    try:
        return storage.put(key, data)
    except Exception as exc:
        log.error("snapshot_store_failed", key=key, error=str(exc))
        return None
