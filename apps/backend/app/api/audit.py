"""Audit log read API + manual retention run (owner: backend-auth). Admin only."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import Principal, get_db, require_role
from app.models.audit_log import AuditLog
from app.schemas.auth import AuditOut, RetentionReportOut, RetentionRunRequest
from app.schemas.common import Page, PageParams
from app.services.audit import log_action

router = APIRouter(tags=["audit"])
admin = Depends(require_role("admin"))


@router.get("/audit", response_model=Page[AuditOut])
def list_audit(
    request: Request,
    actor: str | None = Query(None, max_length=64, description="actor username"),
    action: str | None = Query(None, max_length=64, description="exact, or prefix with trailing *"),
    target_type: str | None = Query(None, max_length=32),
    target_id: str | None = Query(None, max_length=64),
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    params: PageParams = Depends(),
    principal: Principal = admin,
    db: Session = Depends(get_db),
):
    stmt = select(AuditLog)
    if actor:
        stmt = stmt.where(AuditLog.actor_username == actor.lower())
    if action:
        if action.endswith("*"):
            stmt = stmt.where(AuditLog.action.startswith(action[:-1], autoescape=True))
        else:
            stmt = stmt.where(AuditLog.action == action)
    if target_type:
        stmt = stmt.where(AuditLog.target_type == target_type)
    if target_id:
        stmt = stmt.where(AuditLog.target_id == target_id)
    if from_:
        stmt = stmt.where(AuditLog.ts >= from_)
    if to:
        stmt = stmt.where(AuditLog.ts <= to)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(AuditLog.ts.desc(), AuditLog.id.desc())
        .limit(params.limit)
        .offset(params.offset)
    ).all()
    items = [AuditOut.model_validate(r) for r in rows]
    log_action(
        db,
        actor=principal,
        action="audit.view",
        details={"filters": {"actor": actor, "action": action, "target_type": target_type}},
        request=request,
        commit=True,
    )
    return Page[AuditOut](items=items, total=total, limit=params.limit, offset=params.offset)


@router.post("/retention/run", response_model=RetentionReportOut)
def run_retention_now(
    request: Request,
    body: RetentionRunRequest | None = None,
    principal: Principal = admin,
    db: Session = Depends(get_db),
):
    """Run the retention policy synchronously (admin). `dry_run` only counts."""
    from app.services.retention import run_retention

    report = run_retention(db, dry_run=bool(body and body.dry_run))
    log_action(
        db,
        actor=principal,
        action="retention.run",
        details={"dry_run": report.dry_run, **report.as_dict()},
        request=request,
        commit=True,
    )
    return RetentionReportOut(dry_run=report.dry_run, **report.as_dict())
