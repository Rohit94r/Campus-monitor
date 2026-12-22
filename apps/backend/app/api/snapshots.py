"""Snapshot streaming: bytes only ever leave through this auth-checked endpoint."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.deps import Principal, get_db, require_role
from app.core.errors import APIError
from app.core.logging import get_logger
from app.core.metrics import SNAPSHOT_VIEWS
from app.models import Sighting
from app.services.audit import log_view
from app.services.storage import StorageError, get_storage

router = APIRouter()
log = get_logger(__name__)


@router.get("/snapshots/{sighting_id}", tags=["snapshots"])
def get_snapshot(
    sighting_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    s = db.get(Sighting, sighting_id)
    if s is None or not s.snapshot_path:
        raise APIError(404, "NOT_FOUND", "Snapshot not found")
    key = s.snapshot_path
    try:
        storage = get_storage()
        if not storage.exists(key):
            raise APIError(404, "NOT_FOUND", "Snapshot purged or missing")
        stream = storage.stream(key)
        first = next(stream, b"")  # fail early (before headers) if the object is unreadable
    except APIError:
        raise
    except (StorageError, FileNotFoundError, OSError) as exc:
        log.error("snapshot_read_failed", sighting_id=str(sighting_id), error=str(exc))
        raise APIError(404, "NOT_FOUND", "Snapshot unavailable") from None

    def body():
        yield first
        yield from stream

    SNAPSHOT_VIEWS.inc()
    log_view(
        db,
        actor=principal,
        action="snapshot.view",
        target_type="sighting",
        target_id=str(sighting_id),
        request=request,
    )
    return StreamingResponse(
        body(),
        media_type="image/jpeg",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )
