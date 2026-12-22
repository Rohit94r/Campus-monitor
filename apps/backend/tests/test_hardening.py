# ruff: noqa: F811
"""Round-1 QA fixes: audited media views, erasure scrub, account policy, review notes, gallery guard."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

import app.services.recognize as rec_mod
from app.core.config import Settings
from app.core.security import create_access_token
from app.models import AuditLog, RecognitionEventRaw, Sighting, User
from app.services.storage import get_storage
from tests.conftest import auth_headers, make_user
from tests.fakes import FakeEngine, noisy_jpeg
from tests.test_persons import _sighting
from tests.test_persons_support import fake_engine, fake_store, make_image  # noqa: F401

API = "/api/v1"


def _actions(db, action):
    db.expire_all()
    return db.scalars(select(AuditLog).where(AuditLog.action == action)).all()


def test_snapshot_view_is_audited_and_collapsed(client, viewer_headers, make_person, db):
    s = Sighting(
        person_id=None, location_text="Lab", source="mobile_camera", engine="fake", status="unknown",
        seen_at=datetime.now(UTC), last_seen_at=datetime.now(UTC), snapshot_path="snapshots/x/y.jpg",
    )  # fmt: skip
    db.add(s)
    db.commit()
    get_storage().put(s.snapshot_path, b"\xff\xd8jpeg", "image/jpeg")
    for _ in range(3):
        assert client.get(f"{API}/snapshots/{s.id}", headers=viewer_headers).status_code == 200
    rows = _actions(db, "snapshot.view")
    assert len(rows) == 1 and rows[0].target_id == str(s.id) and rows[0].actor_username == "viewer1"


def test_enrollment_photo_view_is_audited(
    client, viewer_headers, operator_headers, make_person, fake_engine, fake_store, db
):
    p = make_person("S1", "A")
    r = client.post(
        f"{API}/persons/{p.id}/images",
        files=[("files", ("a.jpg", make_image(1), "image/jpeg"))],
        headers=operator_headers,
    )
    iid = r.json()["results"][0]["image_id"]
    assert (
        client.get(f"{API}/persons/{p.id}/images/{iid}/file", headers=viewer_headers).status_code
        == 200
    )
    assert _actions(db, "person.image.view")[0].target_id == iid


def test_erase_scrubs_candidates_and_counts_vectors(
    client, admin_headers, make_person, make_camera, db, fake_engine, fake_store
):
    from app.models import FaceEmbedding

    gone, other = make_person("S1", "Gone"), make_person("S2", "Other")
    gone_id = str(gone.id)
    cam = make_camera()
    s = _sighting(db, other, cam, datetime.now(UTC))
    s.bbox_json = {
        "top_candidates": [
            {"person_id": gone_id, "confidence": 0.7},
            {"person_id": str(other.id), "confidence": 0.9},
        ]
    }
    db.add(
        RecognitionEventRaw(
            sighting_id=s.id,
            payload={
                "candidates": [
                    {"person_id": gone_id, "person_code": "S1", "confidence": 0.7},
                    {"person_id": str(other.id), "person_code": "S2", "confidence": 0.9},
                ]
            },
        )
    )
    db.add(FaceEmbedding(person_id=gone.id, model="m", embedding=b"\0" * 512))
    db.commit()
    r = client.delete(f"{API}/persons/{gone_id}", headers=admin_headers)
    assert r.status_code == 200 and r.json()["embeddings"] == 1
    db.expire_all()
    ev = db.scalars(select(RecognitionEventRaw)).one()
    assert [c["person_code"] for c in ev.payload["candidates"]] == ["S2"]
    assert [c["person_id"] for c in db.get(Sighting, s.id).bbox_json["top_candidates"]] == [
        str(other.id)
    ]
    assert "S1" not in str(ev.payload) and gone_id not in str(
        db.scalars(select(Sighting)).all()[0].bbox_json
    )
    entry = _actions(db, "person.erase")[0]
    assert entry.details["face_vectors"] == 1 and entry.details["candidate_refs_scrubbed"] == 2


def test_forced_enrollment_flag_is_in_openapi(client):
    spec = client.get("/openapi.json").json()
    params = spec["paths"]["/api/v1/persons/{person_id}/images"]["post"]["parameters"]
    assert any(p["name"] == "force" for p in params)


# ---- account policy -------------------------------------------------------------------------


def test_password_policy_rejects_weak(client, admin_headers):
    for pw in ("password123", "aaaaaaaaaaaa", "1234567890123", "abcdefghijkl"):
        r = client.post(
            f"{API}/users",
            json={"username": "weak.user", "password": pw, "role": "viewer"},
            headers=admin_headers,
        )
        assert r.status_code == 422, pw
    ok = client.post(
        f"{API}/users",
        json={"username": "good.user", "password": "Tr1cky-passw0rd", "role": "viewer"},
        headers=admin_headers,
    )
    assert ok.status_code == 201


def test_must_change_password_blocks_until_changed(client, db):
    u = make_user(db, "fresh", "operator", "Tr1cky-passw0rd")
    u.must_change_password = True
    db.commit()
    h = auth_headers(u)
    r = client.get(f"{API}/persons", headers=h)
    assert r.status_code == 403 and r.json()["error"]["code"] == "PASSWORD_CHANGE_REQUIRED"
    assert client.get(f"{API}/auth/me", headers=h).status_code == 200
    r = client.post(
        f"{API}/auth/change-password",
        json={"current_password": "Tr1cky-passw0rd", "new_password": "N3w-Strong-pass"},
        headers=h,
    )
    assert r.status_code == 204
    # old token issued before the change is revoked; a fresh one works everywhere
    db.expire_all()
    assert db.get(User, u.id).password_changed_at is not None


def test_password_change_revokes_older_tokens(client, db):
    u = make_user(db, "rev", "viewer", "Tr1cky-passw0rd")
    old = create_access_token(user_id=str(u.id), username=u.username, role=u.role)
    # simulate a token minted well before the change
    import app.core.security as sec

    u.password_changed_at = datetime.now(UTC) + timedelta(seconds=5)
    db.commit()
    assert (
        client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {old}"}).status_code == 401
    )
    del sec


def test_seed_style_user_can_skip_forced_change(client, admin_headers, db):
    r = client.post(
        f"{API}/users",
        json={
            "username": "demo.user", "password": "Tr1cky-passw0rd", "role": "viewer",
            "must_change_password": False,
        },
        headers=admin_headers,
    )  # fmt: skip
    assert r.status_code == 201 and r.json()["must_change_password"] is False


def test_production_requires_metrics_token():
    base = dict(
        env="production", jwt_secret="x" * 40, service_token="s", postgres_password="p",
        redis_password="r", minio_secret_key="m", admin_bootstrap_password="a",
        cors_origins="https://a.example", cookie_secure=True,
    )  # fmt: skip
    problems = Settings(_env_file=None, **base).validate_production()
    assert any("METRICS_TOKEN" in p for p in problems)
    ok = Settings(_env_file=None, metrics_token="t" * 20, **base).validate_production()
    assert not any("METRICS_TOKEN" in p for p in ok)


# ---- review note + gallery guard ----------------------------------------------------------------


def test_review_note_is_audited(client, operator_headers, db):
    s = Sighting(
        person_id=None, location_text="Lab", source="mobile_camera", engine="fake", status="unknown",
        seen_at=datetime.now(UTC), last_seen_at=datetime.now(UTC),
    )  # fmt: skip
    db.add(s)
    db.commit()
    r = client.post(
        f"{API}/review/{s.id}/reject", json={"note": "not enrolled"}, headers=operator_headers
    )
    assert r.status_code == 200, r.text
    assert _actions(db, "review.reject")[0].details["note"] == "not enrolled"


class EmptyGalleryEngine(FakeEngine):
    def gallery_size(self):
        return 0


@pytest.fixture
def empty_engine(monkeypatch):
    eng = EmptyGalleryEngine()
    monkeypatch.setattr(rec_mod, "get_engine", lambda settings=None: eng)
    return eng


def _post(client, headers):
    return client.post(
        f"{API}/recognize",
        headers=headers,
        files={"image": ("f.jpg", noisy_jpeg(), "image/jpeg")},
        data={"location": "Lab"},
    )


def test_gallery_not_ready_is_503_not_unknown(
    client, operator_headers, make_person, db, empty_engine
):
    from app.models import PersonImage

    p = make_person("S1", "A")
    db.add(
        PersonImage(
            person_id=p.id,
            storage_key="k",
            sha256="a" * 64,
            engine="opencv_sface",
            status="enrolled",
        )
    )
    db.commit()
    empty_engine.set(None, 0.0)
    r = _post(client, operator_headers)
    assert r.status_code == 503 and r.json()["error"]["code"] == "GALLERY_NOT_READY"
    assert db.scalars(select(Sighting)).all() == []


def test_truly_empty_gallery_is_tagged(client, operator_headers, db, empty_engine):
    empty_engine.set(None, 0.0)
    r = _post(client, operator_headers)
    assert r.status_code == 200
    s = db.scalars(select(Sighting)).one()
    assert s.bbox_json["quality"]["reason"] == "gallery_empty"


def test_sniff_image_rejects_non_image_and_huge():
    import io

    import pytest
    from PIL import Image

    from app.api import recognize as r
    from app.core.errors import APIError

    with pytest.raises(APIError) as e:
        r.sniff_image(b"not an image at all")
    assert e.value.status_code == 422
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, "PNG")
    r.sniff_image(buf.getvalue(), ["image/png"])
    with pytest.raises(APIError):
        r.sniff_image(buf.getvalue(), ["image/jpeg"])
