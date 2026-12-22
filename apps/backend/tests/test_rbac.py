"""RBAC matrix + users admin API."""

from __future__ import annotations

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.core.deps import get_current_user, require_role
from app.core.errors import install_error_handlers
from app.models import AuditLog, Sighting, User
from tests.conftest import auth_headers, make_user


@pytest.fixture
def role_app(engine):
    app = FastAPI()
    install_error_handlers(app)
    for role in ("viewer", "operator", "admin"):
        app.get(f"/need-{role}", dependencies=[Depends(require_role(role))])(lambda: {"ok": True})
    app.get("/any", dependencies=[Depends(get_current_user)])(lambda: {"ok": True})
    return TestClient(app)


@pytest.mark.parametrize(
    "role,allowed",
    [
        ("viewer", {"viewer": 200, "operator": 403, "admin": 403}),
        ("operator", {"viewer": 200, "operator": 200, "admin": 403}),
        ("admin", {"viewer": 200, "operator": 200, "admin": 200}),
    ],
)
def test_role_matrix(role_app, db, role, allowed):
    h = auth_headers(make_user(db, f"u_{role}", role))
    for need, code in allowed.items():
        assert role_app.get(f"/need-{need}", headers=h).status_code == code, (role, need)
    assert role_app.get("/need-viewer").status_code == 401


USERS = "/api/v1/users"


def test_only_admin_manages_users(client, admin_headers, operator_headers, viewer_headers):
    new = {"username": "newbie", "password": "long-enough-pass", "role": "viewer"}
    for h in (operator_headers, viewer_headers):
        assert client.get(USERS, headers=h).status_code == 403
        assert client.post(USERS, json=new, headers=h).status_code == 403
    assert client.get(USERS).status_code == 401
    assert client.post(USERS, json=new, headers=admin_headers).status_code == 201


def test_user_crud_and_validation(client, admin_headers, db):
    r = client.post(
        USERS,
        json={
            "username": "Zed.Ops",
            "password": "long-enough-pass",
            "role": "operator",
            "email": "z@x.org",
        },
        headers=admin_headers,
    )
    assert r.status_code == 201
    u = r.json()
    assert u["username"] == "zed.ops" and u["must_change_password"] is True
    assert not any(k.startswith("password") for k in u)
    # duplicates / bad input
    dup = {"username": "zed.ops", "password": "long-enough-pass", "role": "viewer"}
    assert client.post(USERS, json=dup, headers=admin_headers).status_code == 409
    assert (
        client.post(USERS, json={**dup, "username": "a b"}, headers=admin_headers).status_code
        == 422
    )
    assert (
        client.post(
            USERS, json={**dup, "username": "ok1", "password": "short"}, headers=admin_headers
        ).status_code
        == 422
    )
    assert (
        client.post(
            USERS, json={**dup, "username": "ok1", "role": "root"}, headers=admin_headers
        ).status_code
        == 422
    )
    # patch
    r = client.patch(
        f"{USERS}/{u['id']}", json={"role": "viewer", "full_name": "Zed"}, headers=admin_headers
    )
    assert r.status_code == 200 and r.json()["role"] == "viewer"
    # list + filter
    r = client.get(USERS, params={"role": "viewer", "q": "zed"}, headers=admin_headers)
    assert r.json()["total"] == 1
    # password reset via patch lets the user log in with new password and forces change
    client.patch(f"{USERS}/{u['id']}", json={"password": "reset-by-admin-1"}, headers=admin_headers)
    ok = client.post(
        "/api/v1/auth/login", json={"username": "zed.ops", "password": "reset-by-admin-1"}
    )
    assert ok.status_code == 200 and ok.json()["user"]["must_change_password"] is True
    # delete
    assert client.delete(f"{USERS}/{u['id']}", headers=admin_headers).status_code == 204
    assert client.get(f"{USERS}/{u['id']}", headers=admin_headers).status_code == 404
    actions = {a.action for a in db.query(AuditLog).all()}
    assert {"user.create", "user.update", "user.delete"} <= actions
    assert all("reset-by-admin" not in str(a.details) for a in db.query(AuditLog).all())


def test_cannot_remove_self_or_last_admin(client, admin_user, admin_headers, db):
    uid = str(admin_user.id)
    assert client.delete(f"{USERS}/{uid}", headers=admin_headers).status_code == 409
    assert (
        client.patch(f"{USERS}/{uid}", json={"role": "viewer"}, headers=admin_headers).status_code
        == 409
    )
    assert (
        client.patch(f"{USERS}/{uid}", json={"is_active": False}, headers=admin_headers).status_code
        == 409
    )
    # a second admin may demote... but not the last one
    other = make_user(db, "admin2", "admin")
    h2 = auth_headers(other)
    assert client.patch(f"{USERS}/{uid}", json={"role": "viewer"}, headers=h2).status_code == 200
    assert (
        client.patch(f"{USERS}/{other.id}", json={"role": "viewer"}, headers=h2).status_code == 409
    )


def test_cannot_delete_user_with_review_history(
    client, admin_headers, operator_user, db, make_person
):
    from app.models.types import utcnow

    s = Sighting(
        status="unknown",
        source="mobile_camera",
        engine="x",
        seen_at=utcnow(),
        last_seen_at=utcnow(),
        reviewed_by=operator_user.id,
    )
    db.add(s)
    db.commit()
    r = client.delete(f"{USERS}/{operator_user.id}", headers=admin_headers)
    assert r.status_code == 409
    assert db.get(User, operator_user.id) is not None
    assert (
        client.patch(
            f"{USERS}/{operator_user.id}", json={"is_active": False}, headers=admin_headers
        ).status_code
        == 200
    )
