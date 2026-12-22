"""Users admin API (owner: backend-auth). All endpoints require the admin role."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.deps import Principal, get_db, require_role
from app.core.errors import APIError
from app.core.security import hash_password
from app.models.enums import UserRole
from app.models.sighting import Sighting
from app.models.types import utcnow
from app.models.user import User
from app.schemas.auth import UserCreate, UserOut, UserUpdate
from app.schemas.common import Page, PageParams
from app.services.audit import log_action

router = APIRouter(tags=["users"])
admin = Depends(require_role("admin"))


def _get(db: Session, user_id: uuid.UUID) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise APIError(404, "NOT_FOUND", "User not found")
    return user


def _active_admin_count(db: Session) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.role == UserRole.admin.value, User.is_active.is_(True))
        )
        or 0
    )


@router.get("/users", response_model=Page[UserOut])
def list_users(
    q: str | None = Query(None, max_length=64),
    role: UserRole | None = None,
    is_active: bool | None = None,
    params: PageParams = Depends(),
    principal: Principal = admin,
    db: Session = Depends(get_db),
):
    stmt = select(User)
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(
            or_(func.lower(User.username).like(like), func.lower(User.full_name).like(like))
        )
    if role:
        stmt = stmt.where(User.role == role.value)
    if is_active is not None:
        stmt = stmt.where(User.is_active.is_(is_active))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(User.username).limit(params.limit).offset(params.offset)).all()
    return Page[UserOut](
        items=[UserOut.model_validate(r) for r in rows],
        total=total,
        limit=params.limit,
        offset=params.offset,
    )


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(
    request: Request,
    body: UserCreate,
    principal: Principal = admin,
    db: Session = Depends(get_db),
):
    if db.query(User.id).filter(User.username == body.username).first():
        raise APIError(409, "CONFLICT", "Username already exists")
    user = User(
        username=body.username,
        email=body.email,
        full_name=body.full_name,
        role=body.role,
        password_hash=hash_password(body.password),
        must_change_password=body.must_change_password,
    )
    db.add(user)
    db.flush()
    log_action(
        db,
        actor=principal,
        action="user.create",
        target_type="user",
        target_id=str(user.id),
        details={"username": user.username, "role": user.role},
        request=request,
    )
    db.commit()
    db.refresh(user)
    return user


@router.get("/users/{user_id}", response_model=UserOut)
def get_user(user_id: uuid.UUID, principal: Principal = admin, db: Session = Depends(get_db)):
    return _get(db, user_id)


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: uuid.UUID,
    request: Request,
    body: UserUpdate,
    principal: Principal = admin,
    db: Session = Depends(get_db),
):
    user = _get(db, user_id)
    data = body.model_dump(exclude_unset=True)
    changed: dict = {}
    demoting = (data.get("role") and data["role"] != UserRole.admin.value) or (
        data.get("is_active") is False
    )
    if demoting and user.role == UserRole.admin.value and user.is_active:
        if user.id == principal.id:
            raise APIError(409, "CONFLICT", "You cannot demote or deactivate yourself")
        if _active_admin_count(db) <= 1:
            raise APIError(409, "CONFLICT", "Cannot demote or deactivate the last active admin")
    if "role" in data and data["role"] is not None and data["role"] != user.role:
        changed["role"] = {"from": user.role, "to": data["role"]}
        user.role = data["role"]
    if (
        "is_active" in data
        and data["is_active"] is not None
        and data["is_active"] != user.is_active
    ):
        changed["is_active"] = data["is_active"]
        user.is_active = data["is_active"]
    for field in ("full_name", "email"):
        if field in data and data[field] != getattr(user, field):
            setattr(user, field, data[field])
            changed[field] = True
    if data.get("password"):
        user.password_hash = hash_password(data["password"])
        user.must_change_password = (
            True if data.get("must_change_password") is None else data["must_change_password"]
        )
        user.password_changed_at = utcnow()
        user.failed_logins = 0
        user.locked_until = None
        changed["password_reset"] = True
    log_action(
        db,
        actor=principal,
        action="user.update",
        target_type="user",
        target_id=str(user.id),
        details={"username": user.username, "changed": changed},
        request=request,
    )
    db.commit()
    db.refresh(user)
    return user


@router.delete("/users/{user_id}", status_code=204)
def delete_user(
    user_id: uuid.UUID,
    request: Request,
    principal: Principal = admin,
    db: Session = Depends(get_db),
):
    user = _get(db, user_id)
    if user.id == principal.id:
        raise APIError(409, "CONFLICT", "You cannot delete yourself")
    if user.role == UserRole.admin.value and user.is_active and _active_admin_count(db) <= 1:
        raise APIError(409, "CONFLICT", "Cannot delete the last active admin")
    referenced = (
        db.query(Sighting.id)
        .filter(or_(Sighting.created_by == user.id, Sighting.reviewed_by == user.id))
        .first()
    )
    if referenced:
        raise APIError(
            409, "CONFLICT", "User has recorded history (reviews); deactivate instead of deleting"
        )
    username = user.username
    try:
        db.delete(user)
        log_action(
            db,
            actor=principal,
            action="user.delete",
            target_type="user",
            target_id=str(user_id),
            details={"username": username},
            request=request,
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise APIError(
            409, "CONFLICT", "User is referenced elsewhere; deactivate instead"
        ) from None
    return Response(status_code=204)
