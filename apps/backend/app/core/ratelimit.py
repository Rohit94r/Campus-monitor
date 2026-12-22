"""slowapi limiter (Redis storage so limits are shared across gunicorn workers).

NOTE (bootstrap): first working version; owned by backend-auth. Usage:
    from app.core.ratelimit import limiter
    @router.post("/login")
    @limiter.limit(lambda: get_settings().rate_limit_login)
    def login(request: Request, ...): ...
The endpoint MUST accept a `request: Request` parameter.
"""

from __future__ import annotations

from fastapi import Request
from slowapi import Limiter

from app.core.config import get_settings


def client_ip(request: Request) -> str:
    """Client IP honouring TRUSTED_PROXY_HOPS entries of X-Forwarded-For (Caddy adds one)."""
    hops = get_settings().trusted_proxy_hops
    xff = request.headers.get("x-forwarded-for")
    if xff and hops > 0:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if parts:
            return parts[-hops] if len(parts) >= hops else parts[0]
    return request.client.host if request.client else "unknown"


def user_or_ip(request: Request) -> str:
    principal = getattr(request.state, "principal_id", None)
    return f"u:{principal}" if principal else f"ip:{client_ip(request)}"


# NOTE: the default limit is evaluated per client IP (before auth resolves a user); /internal/*
# endpoints are @limiter.exempt. Per-user keys apply only to explicit @limiter.limit routes.
_s = get_settings()
limiter = Limiter(
    key_func=user_or_ip,
    storage_uri=_s.rate_limit_storage_uri or _s.redis_url,
    default_limits=[_s.rate_limit_default],
    enabled=_s.rate_limit_enabled,
    swallow_errors=True,  # a Redis outage must not take the API down
    in_memory_fallback_enabled=True,
)
