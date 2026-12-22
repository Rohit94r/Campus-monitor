"""Password hashing + JWT helpers.

NOTE (bootstrap): first working version so deps.py/tests run; owned by backend-auth, who may extend
it (lockout, refresh, etc.) but MUST keep these public names: hash_password, verify_password,
needs_rehash, create_access_token, decode_access_token, TokenError, verify_service_token.
"""

from __future__ import annotations

import hmac
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import Settings, get_settings

_hasher = PasswordHasher()


class TokenError(Exception):
    """Invalid, expired or malformed token."""


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def create_access_token(
    *,
    user_id: str,
    username: str,
    role: str,
    expires_minutes: int | None = None,
    settings: Settings | None = None,
) -> str:
    s = settings or get_settings()
    now = datetime.now(UTC)
    exp = now + timedelta(minutes=expires_minutes or s.access_token_expire_minutes)
    payload = {
        "sub": str(user_id),
        "username": username,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return jwt.encode(payload, s.jwt_secret, algorithm=s.jwt_algorithm)


def decode_access_token(token: str, settings: Settings | None = None) -> dict[str, Any]:
    s = settings or get_settings()
    try:
        return jwt.decode(
            token,
            s.jwt_secret,
            algorithms=[s.jwt_algorithm],
            options={"require": ["sub", "exp"]},
        )
    except jwt.PyJWTError as exc:
        raise TokenError(str(exc)) from exc


def verify_service_token(token: str, settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    if not token or not s.service_token:
        return False
    if s.is_production and s.service_token.startswith("CHANGE_ME"):
        return False
    return hmac.compare_digest(token.encode(), s.service_token.encode())


# --- login lockout policy (per account; the per-IP limit is slowapi's RATE_LIMIT_LOGIN) ---
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15

# A valid argon2 hash of a random string; verified against when the username is unknown so that
# response time does not reveal whether an account exists.
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing-equalisation")


def burn_password_check(password: str) -> None:
    verify_password(password, _DUMMY_HASH)


class SecurityHeadersMiddleware:
    """Pure ASGI middleware adding baseline security headers to every HTTP response.

    The API returns JSON only, so a strict CSP is applied everywhere except the Swagger UI paths.
    HSTS is sent only when COOKIE_SECURE is on (i.e. behind HTTPS). Responses that did not set
    Cache-Control (authenticated JSON) are marked no-store.
    """

    def __init__(self, app, settings: Settings | None = None):
        self.app = app
        self._settings = settings

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        s = self._settings or get_settings()
        path = scope.get("path", "")
        docs = path.startswith(("/docs", "/openapi.json"))

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                present = {k.lower() for k, _ in headers}

                def add(name: bytes, value: str) -> None:
                    if name not in present:
                        headers.append((name, value.encode()))

                add(b"x-content-type-options", "nosniff")
                add(b"x-frame-options", "DENY")
                add(b"referrer-policy", "no-referrer")
                add(b"permissions-policy", "camera=(), microphone=(), geolocation=()")
                add(b"cross-origin-resource-policy", "same-site")
                if not docs:
                    add(b"content-security-policy", "default-src 'none'; frame-ancestors 'none'")
                    if not path.startswith("/metrics"):
                        add(b"cache-control", "no-store")
                if s.cookie_secure:
                    add(b"strict-transport-security", "max-age=31536000; includeSubDomains")
            await send(message)

        await self.app(scope, receive, send_wrapper)
