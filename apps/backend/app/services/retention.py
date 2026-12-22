"""Data-retention policy (owner: backend-auth).

Env (days, 0 = keep forever): RETENTION_SNAPSHOTS_DAYS, RETENTION_RAW_EVENTS_DAYS,
RETENTION_SIGHTINGS_DAYS, RETENTION_AUDIT_DAYS.

Order matters: snapshots first (object deleted, `snapshot_path` nulled, sighting row kept),
then raw events, then whole sightings (older than the sightings window), then audit logs.
Object deletion is best-effort: a storage failure is counted in `errors` and the DB row is left
untouched so the next run retries it (no orphaned DB pointers and no silent data retention).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.metrics import RETENTION_DELETED
from app.models.audit_log import AuditLog
from app.models.raw_event import RecognitionEventRaw
from app.models.sighting import Sighting
from app.models.types import utcnow

log = get_logger("app.retention")
BATCH = 500


@dataclass
class RetentionReport:
    dry_run: bool = False
    snapshots_deleted: int = 0
    raw_events_deleted: int = 0
    sightings_deleted: int = 0
    audit_deleted: int = 0
    objects_deleted: int = 0
    errors: int = 0

    def as_dict(self) -> dict[str, int]:
        d = asdict(self)
        d.pop("dry_run")
        return d


def _related_keys(snapshot_key: str) -> list[str]:
    """The snapshot object plus the optional full-frame object stored beside it."""
    keys = [snapshot_key]
    if snapshot_key.startswith("snapshots/"):
        keys.append("frames/" + snapshot_key[len("snapshots/") :])
    return keys


def _delete_objects(storage: Any, keys: list[str], report: RetentionReport) -> bool:
    ok = True
    for k in keys:
        try:
            storage.delete(k)  # idempotent per the Storage contract
            report.objects_deleted += 1
        except Exception as exc:  # noqa: BLE001
            ok = False
            report.errors += 1
            log.warning("retention_object_delete_failed", key=k, error=str(exc))
    return ok


def _cutoff(now: datetime, days: int) -> datetime | None:
    return now - timedelta(days=days) if days and days > 0 else None


def _purge_snapshots(db, storage, cutoff, report, dry_run) -> None:
    base = (Sighting.snapshot_path.is_not(None), Sighting.last_seen_at < cutoff)
    if dry_run:
        report.snapshots_deleted += len(db.execute(select(Sighting.id).where(*base)).all())
        return
    while True:
        rows = db.execute(
            select(Sighting.id, Sighting.snapshot_path).where(*base).limit(BATCH)
        ).all()
        if not rows:
            break
        done = []
        for sid, key in rows:
            if _delete_objects(storage, _related_keys(key), report):
                done.append(sid)
        if not done:
            break  # storage is failing; stop instead of spinning
        db.execute(
            Sighting.__table__.update().where(Sighting.id.in_(done)).values(snapshot_path=None)
        )
        db.commit()
        report.snapshots_deleted += len(done)
        if len(done) < len(rows):
            break


def _purge_raw(db, storage, cutoff, report, dry_run) -> None:
    base = (RecognitionEventRaw.received_at < cutoff,)
    if dry_run:
        report.raw_events_deleted += len(
            db.execute(select(RecognitionEventRaw.id).where(*base)).all()
        )
        return
    while True:
        rows = db.execute(
            select(RecognitionEventRaw.id, RecognitionEventRaw.image_key).where(*base).limit(BATCH)
        ).all()
        if not rows:
            break
        done = [rid for rid, key in rows if not key or _delete_objects(storage, [key], report)]
        if not done:
            break
        db.execute(delete(RecognitionEventRaw).where(RecognitionEventRaw.id.in_(done)))
        db.commit()
        report.raw_events_deleted += len(done)
        if len(done) < len(rows):
            break


def _purge_sightings(db, storage, cutoff, report, dry_run) -> None:
    base = (Sighting.last_seen_at < cutoff,)
    if dry_run:
        report.sightings_deleted += len(db.execute(select(Sighting.id).where(*base)).all())
        return
    while True:
        rows = db.execute(
            select(Sighting.id, Sighting.snapshot_path).where(*base).limit(BATCH)
        ).all()
        if not rows:
            break
        done = []
        for sid, key in rows:
            if not key or _delete_objects(storage, _related_keys(key), report):
                done.append(sid)
        if not done:
            break
        # raw events pointing at these sightings are detached by FK ON DELETE SET NULL; make it
        # explicit so SQLite-without-pragma and PG behave identically.
        db.execute(
            RecognitionEventRaw.__table__.update()
            .where(RecognitionEventRaw.sighting_id.in_(done))
            .values(sighting_id=None)
        )
        db.execute(delete(Sighting).where(Sighting.id.in_(done)))
        db.commit()
        report.sightings_deleted += len(done)
        if len(done) < len(rows):
            break


def _purge_audit(db, cutoff, report, dry_run) -> None:
    if dry_run:
        report.audit_deleted += len(
            db.execute(select(AuditLog.id).where(AuditLog.ts < cutoff)).all()
        )
        return
    while True:
        ids = db.scalars(select(AuditLog.id).where(AuditLog.ts < cutoff).limit(BATCH)).all()
        if not ids:
            break
        db.execute(delete(AuditLog).where(AuditLog.id.in_(ids)))
        db.commit()
        report.audit_deleted += len(ids)


def run_retention(
    db: Session,
    *,
    settings: Settings | None = None,
    storage: Any | None = None,
    now: datetime | None = None,
    dry_run: bool = False,
) -> RetentionReport:
    """Apply the retention policy. Commits per batch. Returns counts (never raises on storage errors)."""
    s = settings or get_settings()
    now = now or utcnow()
    report = RetentionReport(dry_run=dry_run)
    if storage is None:
        from app.services.storage import get_storage  # owned by backend-recognition

        storage = get_storage(s)

    if c := _cutoff(now, s.retention_snapshots_days):
        _purge_snapshots(db, storage, c, report, dry_run)
    if c := _cutoff(now, s.retention_raw_events_days):
        _purge_raw(db, storage, c, report, dry_run)
    if c := _cutoff(now, s.retention_sightings_days):
        _purge_sightings(db, storage, c, report, dry_run)
    if c := _cutoff(now, s.retention_audit_days):
        _purge_audit(db, c, report, dry_run)

    if not dry_run:
        for kind, n in (
            ("snapshots", report.snapshots_deleted),
            ("raw_events", report.raw_events_deleted),
            ("sightings", report.sightings_deleted),
            ("audit", report.audit_deleted),
        ):
            if n:
                RETENTION_DELETED.labels(kind).inc(n)
    log.info("retention_run", **asdict(report))
    return report
