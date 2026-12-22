"""Auth flow: login, cookie, lockout, token expiry, change-password, rate limit, service token."""

from __future__ import annotations

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.core.deps import Principal, get_current_user, get_service_principal
from app.core.errors import install_error_handlers
from app.core.ratelimit import limiter
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.models import AuditLog, User
from tests.conftest import auth_headers, make_user

CSRF = {"X-Requested-With": "campusface"}


@pytest.fixture(autouse=True)
def _reset_limiter():
    limiter.reset()
    yield
    limiter.reset()


def login(client, username, password="password-12345"):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


def test_password_hash_roundtrip():
    h = hash_password("correct horse battery")
    assert h != "correct horse battery"
    assert verify_password("correct horse battery", h)
    assert not verify_password("wrong", h)
    assert not verify_password("x", "not-a-hash")


def test_login_success_sets_cookie_and_token(client, db):
    make_user(db, "Alice", "operator")
    r = login(client, "alice")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token_type"] == "bearer" and body["expires_in"] > 0
    assert body["user"]["username"] == "alice" and body["user"]["role"] == "operator"
    claims = decode_access_token(body["access_token"])
    assert claims["role"] == "operator"
    set_cookie = r.headers["set-cookie"].lower()
    assert "httponly" in set_cookie and "samesite=lax" in set_cookie
    # bearer works
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200 and me.json()["username"] == "alice"
    assert "password_hash" not in me.text
    row = db.query(AuditLog).filter_by(action="auth.login").one()
    assert row.actor_username == "alice"


def test_cookie_auth_and_csrf_guard(client, db):
    make_user(db, "bob", "operator")
    assert login(client, "bob").status_code == 200  # TestClient keeps the cookie
    assert client.get("/api/v1/auth/me").status_code == 200
    # cookie-authenticated mutation without CSRF header is refused
    r = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "password-12345", "new_password": "another-password-1"},
    )
    assert r.status_code == 403
    r = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "password-12345", "new_password": "another-password-1"},
        headers=CSRF,
    )
    assert r.status_code == 204


def test_logout_clears_cookie_and_audits(client, db):
    make_user(db, "carol", "viewer")
    login(client, "carol")
    r = client.post("/api/v1/auth/logout", headers=CSRF)
    assert r.status_code == 204
    assert "max-age=0" in r.headers["set-cookie"].lower()
    assert db.query(AuditLog).filter_by(action="auth.logout").count() == 1
    assert client.post("/api/v1/auth/logout").status_code == 204  # idempotent, no token


def test_login_failures_generic_and_audited(client, db):
    make_user(db, "dave", "viewer")
    bad_pw = login(client, "dave", "nope")
    unknown = login(client, "ghost", "nope")
    assert bad_pw.status_code == unknown.status_code == 401
    assert bad_pw.json()["error"]["message"] == unknown.json()["error"]["message"]
    assert bad_pw.json()["error"]["code"] == "UNAUTHENTICATED"
    rows = db.query(AuditLog).filter_by(action="auth.login_failed").all()
    assert len(rows) == 2
    assert all("nope" not in str(r.details) for r in rows)  # password never recorded


def test_account_lockout_after_repeated_failures(client, db):
    make_user(db, "erin", "viewer")
    for _ in range(5):
        assert login(client, "erin", "bad").status_code == 401
    limiter.reset()  # isolate the per-account lockout from the per-IP rate limit
    # even the right password is refused while locked
    assert login(client, "erin").status_code == 401
    db.expire_all()
    user = db.query(User).filter_by(username="erin").one()
    assert user.locked_until is not None
    # lock expires -> login works again
    from datetime import timedelta

    from app.models.types import utcnow

    user.locked_until = utcnow() - timedelta(minutes=1)
    db.commit()
    assert login(client, "erin").status_code == 200


def test_inactive_user_cannot_login_or_use_token(client, db):
    u = make_user(db, "frank", "operator")
    headers = auth_headers(u)
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
    u.is_active = False
    db.commit()
    assert login(client, "frank").status_code == 401
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_expired_and_tampered_tokens_rejected(client, db):
    u = make_user(db, "gina", "viewer")
    expired = create_access_token(
        user_id=str(u.id), username="gina", role="viewer", expires_minutes=-5
    )
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired}"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHENTICATED"
    good = create_access_token(user_id=str(u.id), username="gina", role="viewer")
    bad = good[:-3] + ("AAA" if not good.endswith("AAA") else "BBB")
    assert (
        client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bad}"}).status_code == 401
    )
    assert client.get("/api/v1/auth/me").status_code == 401


def test_role_claim_in_token_is_not_trusted(client, db):
    """Role is re-read from the DB: a viewer holding a token claiming admin is still a viewer."""
    u = make_user(db, "hank", "viewer")
    forged = create_access_token(user_id=str(u.id), username="hank", role="admin")
    r = client.get("/api/v1/users", headers={"Authorization": f"Bearer {forged}"})
    assert r.status_code == 403


def test_change_password(client, db):
    u = make_user(db, "ivy", "viewer")
    h = auth_headers(u)
    url = "/api/v1/auth/change-password"
    assert (
        client.post(
            url, json={"current_password": "wrong-password", "new_password": "xK9-" * 3}, headers=h
        ).status_code
        == 403
    )
    assert (
        client.post(
            url, json={"current_password": "password-12345", "new_password": "short"}, headers=h
        ).status_code
        == 422
    )
    assert (
        client.post(
            url,
            json={"current_password": "password-12345", "new_password": "password-12345"},
            headers=h,
        ).status_code
        == 422
    )
    assert (
        client.post(
            url,
            json={"current_password": "password-12345", "new_password": "brand-new-pass-1"},
            headers=h,
        ).status_code
        == 204
    )
    assert login(client, "ivy", "password-12345").status_code == 401
    assert login(client, "ivy", "brand-new-pass-1").status_code == 200


def test_login_rate_limited(client, db):
    codes = [login(client, f"nobody{i}", "x").status_code for i in range(7)]
    assert codes[:5] == [401] * 5
    assert codes[5:] == [429, 429]
    r = login(client, "nobody9", "x")
    assert r.json()["error"]["code"] == "RATE_LIMITED"


def test_service_token_only_on_internal(settings):
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/internal")
    def internal(p: Principal = Depends(get_service_principal)):
        return {"role": p.role}

    @app.get("/user")
    def user(p: Principal = Depends(get_current_user)):
        return {}

    c = TestClient(app)
    tok = {"Authorization": f"Bearer {settings.service_token}"}
    assert c.get("/internal", headers=tok).json() == {"role": "worker"}
    assert c.get("/internal", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.get("/internal").status_code == 401
    assert c.get("/user", headers=tok).status_code == 403


def test_security_headers_middleware():
    from app.core.security import SecurityHeadersMiddleware

    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware)

    @app.get("/x")
    def x():
        return {}

    r = TestClient(app).get("/x")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
