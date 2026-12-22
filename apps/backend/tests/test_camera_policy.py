"""Camera zone filter, unknown_policy=discard (worker + mobile paths), audit, migration."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select

import app.services.recognize as rec_mod
from app.core.metrics import FACES_DISCARDED
from app.models import AuditLog, RecognitionEventRaw, Sighting
from tests.fakes import FakeEngine, noisy_jpeg

API = "/api/v1"


@pytest.fixture
def fake(monkeypatch):
    eng = FakeEngine()
    monkeypatch.setattr(rec_mod, "get_engine", lambda settings=None: eng)
    return eng


def crop_post(client, headers, cam_id, track="t1"):
    return client.post(
        f"{API}/internal/recognize-crop",
        headers=headers,
        files={"crop": ("c.jpg", noisy_jpeg(160, 160), "image/jpeg")},
        data={"meta": json.dumps({"camera_id": str(cam_id), "track_id": track})},
    )


def test_defaults_and_zone_filter(client, admin_headers, viewer_headers):
    a = client.post(
        f"{API}/cameras",
        headers=admin_headers,
        json={"camera_code": "A1", "name": "A", "location": "L", "zone": "perimeter"},
    )
    assert a.status_code == 201 and a.json()["zone"] == "perimeter"
    b = client.post(
        f"{API}/cameras",
        headers=admin_headers,
        json={"camera_code": "B1", "name": "B", "location": "L"},
    )
    assert b.json()["zone"] == "other" and b.json()["unknown_policy"] == "store"
    r = client.get(f"{API}/cameras?zone=perimeter", headers=viewer_headers).json()
    assert [c["camera_code"] for c in r] == ["A1"]
    assert client.get(f"{API}/cameras?zone=bogus", headers=viewer_headers).status_code == 422
    bad = client.post(
        f"{API}/cameras",
        headers=admin_headers,
        json={"camera_code": "C1", "name": "C", "location": "L", "zone": "roof"},
    )
    assert bad.status_code == 422


def test_policy_edit_admin_only_and_audited(client, admin_headers, operator_headers, db):
    cid = client.post(
        f"{API}/cameras",
        headers=admin_headers,
        json={"camera_code": "P1", "name": "P", "location": "L"},
    ).json()["id"]
    r = client.patch(
        f"{API}/cameras/{cid}", headers=operator_headers, json={"unknown_policy": "discard"}
    )
    assert r.status_code == 403
    r = client.patch(
        f"{API}/cameras/{cid}",
        headers=admin_headers,
        json={"unknown_policy": "discard", "zone": "gate"},
    )
    assert (
        r.status_code == 200
        and r.json()["unknown_policy"] == "discard"
        and r.json()["zone"] == "gate"
    )
    acts = [a.action for a in db.scalars(select(AuditLog)).all()]
    assert "camera.policy_change" in acts
    # operators can still edit other fields
    assert (
        client.patch(
            f"{API}/cameras/{cid}", headers=operator_headers, json={"name": "Q"}
        ).status_code
        == 200
    )


def test_worker_discard_stores_nothing_but_logs_identified(
    client, service_headers, make_person, make_camera, db, fake
):
    make_person(code="S1", name="Asha")
    cam = make_camera(location="Fence", zone="perimeter", unknown_policy="discard")
    before = FACES_DISCARDED.labels(str(cam.id))._value.get()
    fake.set("S1", 0.2)
    r = crop_post(client, service_headers, cam.id)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["status"] == "discarded" and b["discarded"] is True and b["sighting_id"] is None
    assert db.scalars(select(Sighting)).all() == []
    assert db.scalars(select(RecognitionEventRaw)).all() == []
    assert FACES_DISCARDED.labels(str(cam.id))._value.get() == before + 1
    # needs_review is discarded too
    fake.set("S1", 0.7)
    assert crop_post(client, service_headers, cam.id, "t2").json()["status"] == "discarded"
    assert db.scalars(select(Sighting)).all() == []
    # identified is logged normally
    fake.set("S1", 0.95)
    ok = crop_post(client, service_headers, cam.id, "t3").json()
    assert ok["status"] == "identified" and ok["sighting_id"]
    assert len(db.scalars(select(Sighting)).all()) == 1


def test_store_policy_unchanged(client, service_headers, make_person, make_camera, db, fake):
    make_person(code="S1")
    cam = make_camera(location="Hall")
    fake.set("S1", 0.2)
    assert crop_post(client, service_headers, cam.id).json()["status"] == "unknown"
    assert len(db.scalars(select(Sighting)).all()) == 1


def test_mobile_discard(client, operator_headers, make_person, make_camera, db, fake):
    make_person(code="S1")
    cam = make_camera(location="Fence", kind="cctv", unknown_policy="discard")
    fake.set("S1", 0.2)
    r = client.post(
        f"{API}/recognize",
        headers=operator_headers,
        files={"image": ("f.jpg", noisy_jpeg(), "image/jpeg")},
        data={"camera_id": str(cam.id)},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "discarded"
    assert db.scalars(select(Sighting)).all() == []
    assert db.scalars(select(RecognitionEventRaw)).all() == []


def test_migration_upgrade_sqlite(tmp_path, monkeypatch):
    from alembic.config import Config

    from alembic import command

    root = Path(__file__).resolve().parents[1]
    db_url = f"sqlite:///{tmp_path / 'mig.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        cfg = Config(str(root / "alembic.ini"))
        cfg.set_main_option("script_location", str(root / "alembic"))
        cfg.set_main_option("sqlalchemy.url", db_url)
        command.upgrade(cfg, "head")
        cols = {c["name"] for c in inspect(create_engine(db_url)).get_columns("cameras")}
        assert {"zone", "unknown_policy"} <= cols
    finally:
        get_settings.cache_clear()
        os.environ.pop("DATABASE_URL", None)
