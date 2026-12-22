"""Auth endpoints: login (rate-limited, lockout), logout, me, change-password (owner: backend-auth)."""

from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import Principal, get_current_user, get_db
from app.core.errors import APIError
from app.core.metrics import LOGIN_FAILURES
from app.core.ratelimit import limiter
from app.core.security import (
    LOCKOUT_MINUTES,
    MAX_FAILED_LOGINS,
    TokenError,
    burn_password_check,
    create_access_token,
    decode_access_token,
    hash_password,
    needs_rehash,
    verify_password,
)
from app.models.types import utcnow
from app.models.user import User
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    LoginResponse,
    LoginUser,
    UserOut,
)
from app.services.audit import log_action

router = APIRouter(tags=["auth"])

_INVALID = "Invalid username or password"


def _set_cookie(response: Response, token: str, max_age: int) -> None:
    s = get_settings()
    response.set_cookie(
        s.cookie_name,
        token,
        max_age=max_age,
        httponly=True,
        secure=s.cookie_secure,
        samesite=s.cookie_samesite,  # type: ignore[arg-type]
        path="/",
    )


@router.post("/auth/login", response_model=LoginResponse)
@limiter.limit(lambda: get_settings().rate_limit_login)
def login(
    request: Request,
    response: Response,
    body: LoginRequest,
    db: Session = Depends(get_db),
) -> LoginResponse:
    settings = get_settings()
    username = body.username.strip().lower()
    user = db.query(User).filter(User.username == username).one_or_none()
    now = utcnow()

    def fail(reason: str) -> APIError:
        LOGIN_FAILURES.inc()
        log_action(
            db,
            actor=None,
            action="auth.login_failed",
            target_type="user",
            target_id=str(user.id) if user else None,
            details={"username": username[:64], "reason": reason},
            request=request,
        )
        db.commit()
        return APIError(401, "UNAUTHENTICATED", _INVALID)

    if user is None:
        burn_password_check(body.password)
        raise fail("unknown_user")
    if user.locked_until is not None and user.locked_until > now:
        burn_password_check(body.password)
        raise fail("locked")
    if not verify_password(body.password, user.password_hash):
        user.failed_logins = (user.failed_logins or 0) + 1
        reason = "bad_password"
        if user.failed_logins >= MAX_FAILED_LOGINS:
            user.locked_until = now + timedelta(minutes=LOCKOUT_MINUTES)
            user.failed_logins = 0
            reason = "bad_password_locked"
        raise fail(reason)
    if not user.is_active:
        raise fail("inactive")

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = now
    actor = Principal(id=user.id, username=user.username, role=user.role)
    log_action(
        db,
        actor=actor,
        action="auth.login",
        target_type="user",
        target_id=str(user.id),
        request=request,
    )
    db.commit()

    expires = settings.access_token_expire_minutes
    token = create_access_token(
        user_id=str(user.id), username=user.username, role=user.role, settings=settings
    )
    _set_cookie(response, token, expires * 60)
    return LoginResponse(
        access_token=token,
        expires_in=expires * 60,
        user=LoginUser.model_validate(user),
    )


@router.post("/auth/logout", status_code=204)
def logout(request: Request, db: Session = Depends(get_db)) -> Response:
    """Clears the cookie. Works with an expired/invalid token too (best-effort audit)."""
    s = get_settings()
    resp = Response(status_code=204)
    resp.delete_cookie(s.cookie_name, path="/")
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else None
    token = token or request.cookies.get(s.cookie_name)
    if token:
        try:
            claims = decode_access_token(token)
            actor = Principal(
                id=uuid.UUID(claims["sub"]),
                username=str(claims.get("username", "")),
                role=str(claims.get("role", "")),
            )
            log_action(db, actor=actor, action="auth.logout", request=request, commit=True)
        except (TokenError, ValueError, KeyError):
            pass
    return resp


@router.get("/auth/me", response_model=UserOut)
def me(principal: Principal = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
    return db.get(User, principal.id)  # type: ignore[return-value]


@router.post("/auth/change-password", status_code=204)
def change_password(
    request: Request,
    body: ChangePasswordRequest,
    principal: Principal = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    user = db.get(User, principal.id)
    if user is None or not verify_password(body.current_password, user.password_hash):
        raise APIError(403, "FORBIDDEN", "Current password is incorrect")
    if body.new_password == body.current_password:
        raise APIError(422, "VALIDATION_ERROR", "New password must differ from the current one")
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    user.password_changed_at = utcnow()
    log_action(
        db,
        actor=principal,
        action="user.password_change",
        target_type="user",
        target_id=str(user.id),
        request=request,
    )
    db.commit()
    return Response(status_code=204)
