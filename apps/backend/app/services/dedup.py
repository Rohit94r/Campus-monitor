"""Sighting de-duplication (docs/contracts.md s5).

Known/provisional persons dedup on (person, camera|location); unknowns on (camera, track_id).
Redis (`SET key sighting_id EX window`) is the fast path; the DB query is the fallback when Redis
is down or the key is missing. The window is measured against the frame timestamp, clamped to now.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models import Sighting
from app.models.enums import SightingStatus

log = get_logger(__name__)

MERGEABLE = (SightingStatus.identified.value, SightingStatus.needs_review.value)
RANK = {"unknown": 0, "needs_review": 1, "identified": 2}


def clamp_ts(frame_ts: datetime | None, now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    if frame_ts is None:
        return now
    if frame_ts.tzinfo is None:
        frame_ts = frame_ts.replace(tzinfo=UTC)
    return min(frame_ts.astimezone(UTC), now)


def person_key(person_id, camera_id, location: str | None = None) -> str:
    place = str(camera_id) if camera_id else f"loc:{(location or '').strip().lower()}"
    return f"dedup:p:{person_id}:{place}"


def track_key(camera_id, track_id: str) -> str:
    return f"dedup:t:{camera_id}:{track_id}"


def _redis_get(redis, key: str) -> uuid.UUID | None:
    if redis is None:
        return None
    try:
        raw = redis.get(key)
    except Exception as exc:
        log.warning("dedup_redis_unavailable", error=str(exc))
        return None
    if not raw:
        return None
    try:
        return uuid.UUID(raw.decode() if isinstance(raw, bytes) else str(raw))
    except ValueError:
        return None


def remember(redis, key: str, sighting_id, window_seconds: int) -> None:
    if redis is None or window_seconds <= 0:
        return
    try:
        redis.set(key, str(sighting_id), ex=window_seconds)
    except Exception as exc:
        log.warning("dedup_redis_unavailable", error=str(exc))


def lock_key(db: Session, key: str) -> None:
    """Postgres advisory transaction lock so concurrent hits for one key serialise."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": key})


def _within(existing: Sighting, ts: datetime, window: int) -> bool:
    return ts - existing.last_seen_at <= timedelta(seconds=window)


def find_existing(
    db: Session,
    redis,
    *,
    person_id: uuid.UUID | None,
    camera_id: uuid.UUID | None,
    location: str | None,
    track_id: str | None,
    frame_ts: datetime,
    window_seconds: int,
) -> tuple[Sighting | None, str | None]:
    """Return (existing_sighting_or_None, redis_key_to_refresh).

    Human-reviewed sightings (confirmed/rejected) are never merged into. Mobile unknowns (no
    track id) never dedup.
    """
    if window_seconds <= 0:
        return None, None
    if person_id is not None:
        key = person_key(person_id, camera_id, location)
    elif camera_id is not None and track_id:
        key = track_key(camera_id, track_id)
    else:
        return None, None

    lock_key(db, key)

    sid = _redis_get(redis, key)
    if sid is not None:
        # Lock the row and refresh it so a concurrent review (confirm/reject) is never overwritten.
        s = db.get(Sighting, sid, with_for_update=True, populate_existing=True)
        if s is not None and _usable(s, person_id, frame_ts, window_seconds):
            return s, key

    # DB fallback / confirmation
    since = frame_ts - timedelta(seconds=window_seconds)
    stmt = select(Sighting).where(Sighting.last_seen_at >= since)
    if person_id is not None:
        stmt = stmt.where(Sighting.person_id == person_id)
        stmt = (
            stmt.where(Sighting.camera_id == camera_id)
            if camera_id
            else stmt.where(Sighting.camera_id.is_(None), Sighting.location_text == location)
        )
        stmt = stmt.where(Sighting.status.in_(MERGEABLE))
    else:
        stmt = stmt.where(
            Sighting.camera_id == camera_id,
            Sighting.track_id == track_id,
            Sighting.status == SightingStatus.unknown.value,
        )
    stmt = stmt.order_by(Sighting.last_seen_at.desc()).limit(1)
    if db.get_bind().dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    s = db.execute(stmt).scalar_one_or_none()
    if s is not None and _within(s, frame_ts, window_seconds):
        return s, key
    if person_id is not None and camera_id is not None and track_id:
        upgraded = _find_unknown_by_track(
            db, redis, person_id, camera_id, track_id, frame_ts, window_seconds
        )
        if upgraded is not None:
            return upgraded, key
    return None, key


def _find_unknown_by_track(
    db, redis, person_id, camera_id, track_id, frame_ts, window_seconds
) -> Sighting | None:
    """A track first seen as unknown/needs_review that now resolves to a person: return that
    sighting (same camera, in window) so the caller upgrades it in place."""
    sid = _redis_get(redis, track_key(camera_id, track_id))
    if sid is None:
        return None
    s = _locked_unknown(db, sid, camera_id, frame_ts, window_seconds)
    if s is not None:
        s.person_id = person_id  # upgrade in place; caller bumps hit_count/status/confidence
        if s.status == SightingStatus.unknown.value:
            s.confidence = 0.0  # so the new (identified/review) decision's confidence wins
    return s


def _locked_unknown(db, sid, camera_id, ts, window) -> Sighting | None:
    s = db.get(Sighting, sid, with_for_update=True, populate_existing=True)
    if (
        s is not None
        and s.camera_id == camera_id
        and s.person_id is None
        and s.status in (SightingStatus.unknown.value, SightingStatus.needs_review.value)
        and _within(s, ts, window)
    ):
        return s
    return None


def _usable(s: Sighting, person_id, ts: datetime, window: int) -> bool:
    if person_id is not None:
        if s.person_id != person_id or s.status not in MERGEABLE:
            return False
    elif s.status != SightingStatus.unknown.value:
        return False
    return _within(s, ts, window)
