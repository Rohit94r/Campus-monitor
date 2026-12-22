"""Audit trail writer (owner: backend-auth).

`log_action` adds an AuditLog row to the caller's session and flushes; the CALLER commits, so the
audit entry is atomic with the action it records. Details never contain secrets, image bytes or
embeddings: sensitive keys are redacted and long strings truncated.
"""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from sqlalchemy.orm import Session

from app.core.deps import Principal
from app.core.metrics import AUDIT_EVENTS
from app.models.audit_log import AuditLog

REDACTED = "[redacted]"
_SENSITIVE = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "embedding",
    "image_bytes",
    "image_data",
    "crop_bytes",
    "api_key",
)
_MAX_STR = 500
_MAX_DEPTH = 4


def _sanitize(value: Any, depth: int = 0) -> Any:
    if depth > _MAX_DEPTH:
        return "[truncated]"
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            key = str(k)
            if any(s in key.lower() for s in _SENSITIVE):
                out[key] = REDACTED
            else:
                out[key] = _sanitize(v, depth + 1)
        return out
    if isinstance(value, list | tuple | set):
        return [_sanitize(v, depth + 1) for v in list(value)[:100]]
    if isinstance(value, bytes | bytearray | memoryview):
        return f"[{len(value)} bytes omitted]"
    if isinstance(value, str) and len(value) > _MAX_STR:
        return value[:_MAX_STR] + "..."
    return value


def sanitize_details(details: dict[str, Any] | None) -> dict[str, Any] | None:
    if not details:
        return None
    return jsonable_encoder(_sanitize(details))


def log_action(
    db: Session,
    *,
    actor: Principal | None,
    action: str,
    target_type: str | None = None,
    target_id: str | None = None,
    details: dict[str, Any] | None = None,
    request: Request | None = None,
    commit: bool = False,
) -> AuditLog:
    ip = ua = rid = None
    if request is not None:
        from app.core.ratelimit import client_ip

        ip = client_ip(request)[:64]
        ua = (request.headers.get("user-agent") or "")[:255] or None
        rid = getattr(request.state, "request_id", None)
    row = AuditLog(
        actor_id=actor.id if actor else None,
        actor_username=(actor.username if actor else "system")[:64],
        actor_role=actor.role if actor else None,
        action=action[:64],
        target_type=target_type[:32] if target_type else None,
        target_id=str(target_id)[:64] if target_id is not None else None,
        details=sanitize_details(details),
        ip=ip,
        user_agent=ua,
        request_id=str(rid)[:64] if rid else None,
    )
    db.add(row)
    db.flush()
    AUDIT_EVENTS.labels(action).inc()
    if commit:
        db.commit()
    return row


def log_view(
    db: Session,
    *,
    actor: Principal,
    action: str,
    target_type: str,
    target_id: str,
    request: Request | None = None,
    collapse_seconds: int = 60,
) -> None:
    """Audit a read of biometric media. Repeats by the same actor on the same target within
    `collapse_seconds` collapse into one row (a dashboard grid reloading must not flood the log).
    Always commits its own row; never raises into the caller."""
    from datetime import timedelta

    from sqlalchemy import select

    from app.models.types import utcnow

    try:
        since = utcnow() - timedelta(seconds=collapse_seconds)
        exists = db.scalar(
            select(AuditLog.id)
            .where(
                AuditLog.actor_id == actor.id,
                AuditLog.action == action,
                AuditLog.target_id == str(target_id),
                AuditLog.ts >= since,
            )
            .limit(1)
        )
        if exists is None:
            log_action(
                db,
                actor=actor,
                action=action,
                target_type=target_type,
                target_id=target_id,
                request=request,
                commit=True,
            )
    except Exception:  # pragma: no cover - audit read-logging must not break media delivery
        db.rollback()
