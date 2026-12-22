"""Dashboard overview statistics (GET /stats/overview). All day boundaries are UTC."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models import Camera, Person, Sighting
from app.models.enums import SightingStatus
from app.services.cameras import effective_status
from app.services.persons import get_engine_

log = get_logger(__name__)

ENGINE_CACHE_SECONDS = 15.0
_engine_cache: dict[str, Any] = {"at": 0.0, "value": None}


def engine_status() -> dict[str, Any]:
    """Engine health, cached briefly (CompreFace health is an HTTP call)."""
    now = time.monotonic()
    if _engine_cache["value"] is not None and now - _engine_cache["at"] < ENGINE_CACHE_SECONDS:
        return _engine_cache["value"]
    try:
        engine = get_engine_()
        health = engine.health()
        value = {"name": engine.name, "ok": bool(health.get("ok"))}
    except Exception as exc:  # noqa: BLE001 - dashboard must render even if the engine is down
        log.warning("stats_engine_health_failed", error=str(exc))
        value = {"name": "unknown", "ok": False}
    _engine_cache.update(at=now, value=value)
    return value


def reset_engine_cache() -> None:
    _engine_cache.update(at=0.0, value=None)


def overview(db: Session, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    hour_ago = now - timedelta(hours=1)

    person_rows = dict(db.execute(select(Person.role, func.count()).group_by(Person.role)).all())
    active_people = db.scalar(
        select(func.count()).select_from(Person).where(Person.status == "active")
    )

    cameras = db.scalars(select(Camera)).all()
    monitored = [c for c in cameras if c.active and c.kind == "cctv"]
    online = sum(1 for c in monitored if effective_status(c, now) == "online")

    by_status = dict(
        db.execute(
            select(Sighting.status, func.count())
            .where(Sighting.seen_at >= day_start)
            .group_by(Sighting.status)
        ).all()
    )
    today_total = sum(by_status.values())
    last_hour = db.scalar(
        select(func.count()).select_from(Sighting).where(Sighting.last_seen_at >= hour_ago)
    )
    identified_today = by_status.get("identified", 0) + by_status.get("confirmed", 0)
    review_queue = db.scalar(
        select(func.count())
        .select_from(Sighting)
        .where(
            Sighting.status.in_((SightingStatus.needs_review.value, SightingStatus.unknown.value))
        )
    )

    loc = func.coalesce(Sighting.location_text, Camera.location)
    top_locations = [
        {"location": name, "count": n}
        for name, n in db.execute(
            select(loc, func.count())
            .select_from(Sighting)
            .outerjoin(Camera, Camera.id == Sighting.camera_id)
            .where(Sighting.seen_at >= day_start, loc.is_not(None))
            .group_by(loc)
            .order_by(func.count().desc(), loc)
            .limit(5)
        )
    ]
    top_cameras = [
        {"camera_id": cid, "name": name, "count": n}
        for cid, name, n in db.execute(
            select(Camera.id, Camera.name, func.count())
            .join(Sighting, Sighting.camera_id == Camera.id)
            .where(Sighting.seen_at >= day_start)
            .group_by(Camera.id, Camera.name)
            .order_by(func.count().desc(), Camera.name)
            .limit(5)
        )
    ]

    # Hourly buckets for the last 24 h (computed in Python: portable across PG/SQLite).
    start = (now - timedelta(hours=23)).replace(minute=0, second=0, microsecond=0)
    buckets = {start + timedelta(hours=i): 0 for i in range(24)}
    for (seen,) in db.execute(select(Sighting.seen_at).where(Sighting.seen_at >= start)):
        key = seen.replace(minute=0, second=0, microsecond=0)
        if key in buckets:
            buckets[key] += 1

    return {
        "persons": {
            "total": sum(person_rows.values()),
            "students": person_rows.get("student", 0),
            "teachers": person_rows.get("teacher", 0),
            "active": active_people or 0,
        },
        "cameras": {"total": len(cameras), "online": online, "offline": len(monitored) - online},
        "sightings": {
            "today": today_total,
            "last_hour": last_hour or 0,
            "identified_today": identified_today,
            "unknown_today": by_status.get("unknown", 0),
            "needs_review_today": by_status.get("needs_review", 0),
        },
        "review_queue": review_queue or 0,
        "top_cameras": top_cameras,
        "top_locations": top_locations,
        "hourly": [{"hour": h, "count": c} for h, c in sorted(buckets.items())],
        "engine": engine_status(),
    }
