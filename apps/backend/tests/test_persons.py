# ruff: noqa: F811
"""Persons CRUD, search, last-seen, timeline, erasure."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import AuditLog, Camera, FaceEmbedding, Person, PersonImage, Sighting
from tests.test_persons_support import fake_engine, fake_store, make_image  # noqa: F401

API = "/api/v1"


def _sighting(db, person, camera, seen, *, status="identified", conf=0.9, hits=1, last=None):
    s = Sighting(
        person_id=person.id if person else None,
        camera_id=camera.id if camera else None,
        location_text=None if camera else "Library",
        source="cctv_rtsp",
        status=status,
        seen_at=seen,
        last_seen_at=last or seen,
        hit_count=hits,
        confidence=conf,
        engine="fake",
        snapshot_path=f"snapshots/{seen:%Y/%m/%d}/x.jpg",
    )
    db.add(s)
    db.commit()
    return s


def test_create_and_duplicate(client, operator_headers, db):
    body = {
        "person_code": "S1001",
        "name": "Asha Patel",
        "role": "student",
        "department": "CS",
        "consent_reference": "F-1",
    }
    r = client.post(f"{API}/persons", json=body, headers=operator_headers)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["image_count"] == 0 and out["last_seen"] is None and out["status"] == "active"
    # duplicate (also case-insensitively) -> 409 with existing_id
    for code in ("S1001", "s1001"):
        r2 = client.post(
            f"{API}/persons", json={**body, "person_code": code}, headers=operator_headers
        )
        assert r2.status_code == 409
        err = r2.json()["error"]
        assert err["code"] == "DUPLICATE_PERSON_CODE" and err["details"]["existing_id"] == out["id"]
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "person.create")).all()
    assert len(audit) == 1 and audit[0].target_id == out["id"]


def test_validation_and_rbac(client, viewer_headers, operator_headers):
    bad = {"person_code": "bad code!", "name": "X", "role": "student"}
    assert client.post(f"{API}/persons", json=bad, headers=operator_headers).status_code == 422
    bad = {"person_code": "S1", "name": "X", "role": "alien"}
    assert client.post(f"{API}/persons", json=bad, headers=operator_headers).status_code == 422
    ok = {"person_code": "S1", "name": "X", "role": "student"}
    assert client.post(f"{API}/persons", json=ok, headers=viewer_headers).status_code == 403
    assert client.get(f"{API}/persons").status_code == 401
    assert client.get(f"{API}/persons", headers=viewer_headers).status_code == 200


def test_search_filters_and_counts(client, viewer_headers, make_person, db):
    a = make_person("S1", "Asha Patel", "student", department="CS")
    make_person("T1", "Dr Rao", "teacher", department="Math")
    make_person("S2", "Bilal Khan", "student", department="CS", status="inactive")
    db.add(
        PersonImage(
            person_id=a.id, storage_key="k", sha256="a" * 64, engine="fake", status="enrolled"
        )
    )
    db.add(
        PersonImage(
            person_id=a.id, storage_key="k2", sha256="b" * 64, engine="fake", status="failed"
        )
    )
    db.commit()

    def names(**params):
        r = client.get(f"{API}/persons", params=params, headers=viewer_headers)
        assert r.status_code == 200
        return [p["name"] for p in r.json()["items"]], r.json()

    assert names()[0] == ["Asha Patel", "Bilal Khan", "Dr Rao"]
    assert names(q="asha")[0] == ["Asha Patel"]
    assert names(q="t1")[0] == ["Dr Rao"]  # code match, case-insensitive
    assert names(q="%")[0] == []  # LIKE wildcards are escaped
    assert names(role="teacher")[0] == ["Dr Rao"]
    assert names(department="cs")[0] == ["Asha Patel", "Bilal Khan"]
    assert names(status="inactive")[0] == ["Bilal Khan"]
    _, page = names(limit=1, offset=1)
    assert page["total"] == 3 and len(page["items"]) == 1
    asha = next(p for p in names()[1]["items"] if p["person_code"] == "S1")
    assert asha["image_count"] == 1  # only 'enrolled' images count


def test_patch_person(client, operator_headers, make_person, db):
    p = make_person("S9", "Old Name", "student")
    r = client.patch(
        f"{API}/persons/{p.id}",
        json={"name": "New Name", "status": "inactive", "department": "Physics"},
        headers=operator_headers,
    )
    assert r.status_code == 200
    assert r.json()["name"] == "New Name" and r.json()["status"] == "inactive"
    # person_code is immutable
    r = client.patch(f"{API}/persons/{p.id}", json={"person_code": "X"}, headers=operator_headers)
    assert r.status_code == 422
    assert (
        client.get(f"{API}/persons/{p.id}", headers=operator_headers).json()["department"]
        == "Physics"
    )
    assert (
        client.patch(
            f"{API}/persons/00000000-0000-0000-0000-000000000000",
            json={"name": "x"},
            headers=operator_headers,
        ).status_code
        == 404
    )
    log = db.scalars(select(AuditLog).where(AuditLog.action == "person.update")).one()
    assert set(log.details["fields"]) == {"name", "status", "department"}


def test_last_seen_and_timeline_collapse(client, viewer_headers, make_person, make_camera, db):
    p = make_person("S1", "Asha")
    gate = make_camera("GATE", "Gate", "Main Gate")
    lib = make_camera("LIB", "Lib", "Library")
    t0 = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
    # gate 09:00 (+2 min later again -> collapsed), library 09:30, gate 12:00 (gap too long)
    _sighting(db, p, gate, t0, hits=3, conf=0.82, last=t0 + timedelta(seconds=40))
    _sighting(db, p, gate, t0 + timedelta(minutes=2), hits=2, conf=0.95)
    _sighting(db, p, lib, t0 + timedelta(minutes=30), conf=0.9)
    _sighting(db, p, gate, t0 + timedelta(hours=3), conf=0.85)
    _sighting(db, p, gate, t0 + timedelta(hours=4), status="needs_review", conf=0.7)

    r = client.get(f"{API}/persons/{p.id}/last-seen", headers=viewer_headers)
    ls = r.json()["last_seen"]
    assert ls["camera_name"] == "Gate" and ls["location"] == "Main Gate"
    assert ls["seen_at"].startswith("2026-01-05T12:00:00")  # needs_review is NOT last-seen

    r = client.get(f"{API}/persons/{p.id}/timeline", headers=viewer_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3
    locs = [i["location"] for i in body["items"]]
    assert locs == ["Main Gate", "Library", "Main Gate"]  # newest first
    oldest = body["items"][-1]
    assert oldest["merged_count"] == 2 and oldest["hit_count"] == 5 and oldest["confidence"] == 0.95
    assert oldest["seen_at"].startswith("2026-01-05T09:00:00")
    assert oldest["last_seen_at"].startswith("2026-01-05T09:02:00")
    assert oldest["snapshot_url"].startswith("/api/v1/snapshots/")

    raw = client.get(f"{API}/persons/{p.id}/timeline?collapse=false", headers=viewer_headers).json()
    assert raw["total"] == 4
    withrev = client.get(
        f"{API}/persons/{p.id}/timeline?collapse=false&include_review=true", headers=viewer_headers
    ).json()
    assert withrev["total"] == 5

    # date range + camera filter
    start = (t0 + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
    end = (t0 + timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    rng = client.get(
        f"{API}/persons/{p.id}/timeline", params={"from": start, "to": end}, headers=viewer_headers
    ).json()
    assert [i["location"] for i in rng["items"]] == ["Library"]
    cam = client.get(
        f"{API}/persons/{p.id}/timeline", params={"camera_id": str(gate.id)}, headers=viewer_headers
    ).json()
    assert {i["camera_name"] for i in cam["items"]} == {"Gate"}
    bad = client.get(
        f"{API}/persons/{p.id}/timeline", params={"from": end, "to": start}, headers=viewer_headers
    )
    assert bad.status_code == 422
    # timeline views are audited
    assert db.scalars(select(AuditLog).where(AuditLog.action == "person.view_timeline")).all()


def test_timeline_adhoc_mobile_location(client, viewer_headers, make_person, db):
    p = make_person("S2", "Bilal")
    t0 = datetime(2026, 1, 6, 8, 0, tzinfo=UTC)
    _sighting(db, p, None, t0)
    body = client.get(f"{API}/persons/{p.id}/timeline", headers=viewer_headers).json()
    assert body["items"][0]["location"] == "Library" and body["items"][0]["camera_id"] is None


def test_erase_person(
    client, admin_headers, operator_headers, make_person, make_camera, db, fake_engine, fake_store
):
    p = make_person("S1", "Asha")
    other = make_person("S2", "Other")
    pid, other_id = p.id, other.id
    cam = make_camera()
    img = make_image(1)
    r = client.post(
        f"{API}/persons/{p.id}/images",
        files=[("files", ("a.jpg", img, "image/jpeg"))],
        headers=operator_headers,
    )
    assert r.json()["results"][0]["status"] == "enrolled"
    s = _sighting(db, p, cam, datetime.now(UTC))
    fake_store.put(s.snapshot_path, b"snap")
    _sighting(db, other, cam, datetime.now(UTC))
    db.add(FaceEmbedding(person_id=p.id, model="m", embedding=b"\0" * 512))
    db.commit()

    assert client.delete(f"{API}/persons/{p.id}", headers=operator_headers).status_code == 403
    r = client.delete(f"{API}/persons/{p.id}", headers=admin_headers)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "erased": True,
        "images": 1,
        "embeddings": 1,
        "snapshots": 1,
        "sightings": 1,
    }
    db.expire_all()
    assert db.get(Person, pid) is None
    assert fake_engine.deleted_subjects == ["S1"] and not fake_engine.faces
    assert not [
        k for k in fake_store.objects if k.startswith("enrollment/") or k.startswith("snapshots/")
    ]
    assert db.scalars(select(Sighting)).all()[0].person_id == other_id  # others untouched
    entry = db.scalars(select(AuditLog).where(AuditLog.action == "person.erase")).one()
    assert entry.details["person_code"] == "S1" and "name" not in entry.details
    assert client.delete(f"{API}/persons/{pid}", headers=admin_headers).status_code == 404


def test_erase_fails_loudly_when_engine_down(
    client, admin_headers, make_person, db, fake_engine, fake_store
):
    p = make_person("S1", "Asha")
    fake_engine.down = True
    r = client.delete(f"{API}/persons/{p.id}", headers=admin_headers)
    assert r.status_code == 503 and r.json()["error"]["code"] == "ENGINE_UNAVAILABLE"
    assert db.get(Person, p.id) is not None  # nothing deleted when the engine could not comply


def test_camera_deleted_keeps_location(db, make_person, make_camera):
    p = make_person("S1")
    cam = make_camera("C1", "Cam", "Cafeteria")
    s = _sighting(db, p, cam, datetime.now(UTC))
    s.location_text = None
    db.commit()
    from app.services import cameras as csvc

    csvc.delete_camera(db, cam, None)
    db.refresh(s)
    assert s.camera_id is None and s.location_text == "Cafeteria"
    assert db.scalar(select(Camera).where(Camera.id == cam.id)) is None
