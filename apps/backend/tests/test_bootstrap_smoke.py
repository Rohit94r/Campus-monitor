"""Smoke tests for the bootstrap skeleton (config, models, deps, health, error envelope)."""

import pytest

from app.core.config import Settings
from app.core.deps import Principal, require_role
from app.main import ensure_bootstrap_admin
from app.models import Sighting
from app.recognition.base import calibrate


def test_thresholds_for_overrides():
    s = Settings(match_threshold=0.8, unknown_threshold=0.6, match_threshold_sface=0.9)
    assert s.thresholds_for("opencv_sface") == (0.9, 0.6)
    assert s.thresholds_for("compreface") == (0.8, 0.6)


def test_threshold_invariant_enforced():
    with pytest.raises(ValueError):
        Settings(match_threshold=0.5, unknown_threshold=0.7)


def test_production_validation_flags_placeholders():
    s = Settings(env="production", jwt_secret="CHANGE_ME_JWT")
    assert any("JWT_SECRET" in p for p in s.validate_production())


def test_derived_urls():
    s = Settings(postgres_password="p@ss/word", database_url="")
    assert "p%40ss%2Fword" in s.database_url


def test_calibrate_anchor():
    assert calibrate(0.363, 0.363) == pytest.approx(0.8)
    assert calibrate(0.0, 0.363) == 0.0 and calibrate(1.0, 0.363) == 1.0
    assert calibrate(0.272, 0.363) == pytest.approx(0.6, abs=0.001)


def test_health_db_ok(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["checks"]["db"] == "ok" and body["checks"]["redis"] == "ok"
    assert r.headers["x-request-id"]


def test_public_config(client):
    r = client.get("/api/v1/config/public")
    assert r.status_code == 200 and r.json()["match_threshold"] == 0.8


def test_error_envelope_404(client):
    r = client.get("/api/v1/nope")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_metrics_endpoint(client):
    assert b"http_requests_total" in client.get("/metrics").content


def test_bootstrap_admin_idempotent(engine, settings):
    assert ensure_bootstrap_admin(settings) is True
    assert ensure_bootstrap_admin(settings) is False


def test_rbac_dependency(db, admin_user, viewer_user):
    from app.core.errors import APIError

    dep = require_role("operator")
    assert dep(Principal(admin_user.id, "a", "admin")).role == "admin"
    with pytest.raises(APIError) as e:
        dep(Principal(viewer_user.id, "v", "viewer"))
    assert e.value.status_code == 403


def test_service_token_rejected_on_user_endpoints(client, service_headers):
    from fastapi import Depends

    from app.main import app

    @app.get("/api/v1/_probe_user")
    def _probe(p=Depends(require_role("viewer"))):  # noqa: B008
        return {"ok": True}

    assert client.get("/api/v1/_probe_user", headers=service_headers).status_code == 403


def test_auth_roundtrip_and_inactive_user(client, db, viewer_user, viewer_headers):
    from fastapi import Depends

    from app.main import app

    @app.get("/api/v1/_probe_me")
    def _me(p=Depends(require_role("viewer"))):  # noqa: B008
        return {"u": p.username}

    assert client.get("/api/v1/_probe_me", headers=viewer_headers).json() == {"u": "viewer1"}
    assert client.get("/api/v1/_probe_me").status_code == 401
    viewer_user.is_active = False
    db.commit()
    assert client.get("/api/v1/_probe_me", headers=viewer_headers).status_code == 401


def test_sighting_check_constraint(db, make_person):
    from sqlalchemy.exc import IntegrityError

    db.add(Sighting(status="identified", person_id=None, source="manual", engine="x"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
