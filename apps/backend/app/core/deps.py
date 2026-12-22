"""FastAPI dependencies: DB session, Redis, auth principal, RBAC.

get_current_user / require_role are functional (JWT bearer or httpOnly cookie, user re-loaded from
DB on every request so deactivation takes effect immediately). backend-auth may extend them; keep
the names and the `Principal` shape.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import lru_cache

import redis as redis_lib
from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.db import get_sessionmaker
from app.core.errors import APIError
from app.core.security import TokenError, decode_access_token, verify_service_token
from app.models.enums import ROLE_RANK, UserRole
from app.models.user import User

CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "campusface"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
PASSWORD_CHANGE_OK_SUFFIXES = ("/auth/change-password", "/auth/me", "/auth/logout")


@dataclass
class Principal:
    id: uuid.UUID | None
    username: str
    role: str  # admin|operator|viewer|worker
    is_service: bool = False


def get_db() -> Iterator[Session]:
    """Request-scoped session. Routers/services commit explicitly."""
    session = get_sessionmaker()()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@lru_cache
def _redis_client(url: str) -> redis_lib.Redis:
    return redis_lib.Redis.from_url(url, socket_timeout=3, socket_connect_timeout=3)


def get_redis() -> redis_lib.Redis:
    """Shared Redis client (bytes). Tests override with fakeredis via dependency_overrides."""
    return _redis_client(get_settings().redis_url)


def _extract_token(request: Request, settings: Settings) -> tuple[str | None, bool]:
    """Return (token, from_cookie)."""
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip(), False
    cookie = request.cookies.get(settings.cookie_name)
    if cookie:
        return cookie, True
    return None, False


def get_current_user(request: Request, db: Session = Depends(get_db)) -> Principal:
    settings = get_settings()
    token, from_cookie = _extract_token(request, settings)
    if not token:
        raise APIError(401, "UNAUTHENTICATED", "Authentication required")
    if verify_service_token(token, settings):
        # The worker token is valid ONLY on /internal/*.
        raise APIError(403, "FORBIDDEN", "Service token is not valid on this endpoint")
    if from_cookie and request.method not in SAFE_METHODS:
        if request.headers.get(CSRF_HEADER) != CSRF_VALUE:  # CSRF guard for cookie auth
            raise APIError(403, "FORBIDDEN", "Missing X-Requested-With header")
    try:
        claims = decode_access_token(token, settings)
        user_id = uuid.UUID(claims["sub"])
    except (TokenError, ValueError, KeyError):
        raise APIError(401, "UNAUTHENTICATED", "Invalid or expired token") from None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise APIError(401, "UNAUTHENTICATED", "Invalid or expired token")
    changed_at = user.password_changed_at
    if changed_at is not None and int(claims.get("iat", 0)) < int(changed_at.timestamp()):
        raise APIError(401, "UNAUTHENTICATED", "Token revoked by password change")
    if (
        settings.enforce_password_change
        and user.must_change_password
        and not request.url.path.rstrip("/").endswith(PASSWORD_CHANGE_OK_SUFFIXES)
    ):
        raise APIError(
            403,
            "PASSWORD_CHANGE_REQUIRED",
            "You must change your password (POST /api/v1/auth/change-password) before continuing",
        )
    request.state.principal_id = str(user.id)
    return Principal(id=user.id, username=user.username, role=user.role)


def require_role(minimum: str | UserRole) -> Callable[..., Principal]:
    """Inclusive RBAC: admin > operator > viewer. Usage: Depends(require_role("operator"))."""
    need = ROLE_RANK[UserRole(minimum)]

    def _dep(principal: Principal = Depends(get_current_user)) -> Principal:
        if ROLE_RANK.get(UserRole(principal.role), 0) < need:
            raise APIError(403, "FORBIDDEN", f"Requires role {UserRole(minimum).value} or higher")
        return principal

    return _dep


def get_service_principal(request: Request) -> Principal:
    """Auth for /api/v1/internal/*: static SERVICE_TOKEN bearer (constant-time compare)."""
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not verify_service_token(token, get_settings()):
        raise APIError(401, "UNAUTHENTICATED", "Invalid service token")
    return Principal(id=None, username="worker", role="worker", is_service=True)
