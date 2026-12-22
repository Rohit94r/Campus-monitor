# ruff: noqa: F811
"""Enrollment: upload validation, idempotency, limits, duplicate identity, bulk import, reindex."""

from __future__ import annotations

import io
import zipfile

from sqlalchemy import select

from app.models import AuditLog, Person, PersonImage
from app.services import enrollment as svc
from tests.test_persons_support import fake_engine, fake_store, make_image  # noqa: F401

API = "/api/v1"


def _up(client, headers, person, *images, names=None):
    files = [
        ("files", ((names or [f"f{i}.jpg" for i in range(len(images))])[i], d, "image/jpeg"))
        for i, d in enumerate(images)
    ]
    return client.post(f"{API}/persons/{person.id}/images", files=files, headers=headers)


def test_enroll_ok_and_idempotent(
    client, operator_headers, make_person, db, fake_engine, fake_store
):
    p = make_person("S1")
    img = make_image(1)
    r = _up(client, operator_headers, p, img)
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["results"][0]["status"] == "enrolled" and res["image_count"] == 1
    image = db.scalars(select(PersonImage)).one()
    assert image.engine == "fake" and image.engine_face_id == "face-1" and len(image.sha256) == 64
    assert image.storage_key in fake_store.objects

    # same bytes again -> graceful duplicate, no second engine face / row
    r2 = _up(client, operator_headers, p, img).json()
    assert r2["results"][0]["status"] == "duplicate"
    assert r2["results"][0]["image_id"] == str(image.id) and r2["image_count"] == 1
    assert len(fake_engine.faces) == 1
    assert len(db.scalars(select(PersonImage)).all()) == 1
    # same bytes twice in ONE request
    r3 = _up(client, operator_headers, p, make_image(2), make_image(2)).json()
    assert [x["status"] for x in r3["results"]] == ["enrolled", "duplicate"]
    assert db.scalars(select(AuditLog).where(AuditLog.action == "person.image.add")).all()


def test_face_rules(client, operator_headers, make_person, fake_engine, fake_store):
    p = make_person("S1")
    res = _up(
        client,
        operator_headers,
        p,
        make_image(10, faces=0),
        make_image(11, faces=2),
        make_image(12, size=20),
        make_image(13),
        names=["none.jpg", "two.jpg", "small.jpg", "ok.jpg"],
    ).json()
    got = {r["filename"]: (r["status"], r.get("reason")) for r in res["results"]}
    assert got == {
        "none.jpg": ("failed", "NO_FACE_DETECTED"),
        "two.jpg": ("failed", "MULTIPLE_FACES"),
        "small.jpg": ("failed", "FACE_TOO_SMALL"),
        "ok.jpg": ("enrolled", None),
    }
    assert res["image_count"] == 1  # failures never abort the batch and are not stored


def test_file_validation(
    client, operator_headers, make_person, fake_engine, fake_store, monkeypatch
):
    p = make_person("S1")
    res = _up(client, operator_headers, p, b"not an image", names=["x.jpg"]).json()
    assert res["results"][0]["reason"] == "UNSUPPORTED_MEDIA_TYPE"
    gif = io.BytesIO()
    from PIL import Image

    Image.new("RGB", (100, 100)).save(gif, "GIF")
    assert _up(client, operator_headers, p, gif.getvalue()).json()["results"][0]["reason"] == (
        "UNSUPPORTED_MEDIA_TYPE"
    )
    monkeypatch.setenv("MAX_UPLOAD_MB", "0")
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        r = _up(client, operator_headers, p, make_image(3)).json()
        assert r["results"][0]["reason"] == "PAYLOAD_TOO_LARGE"
    finally:
        monkeypatch.delenv("MAX_UPLOAD_MB")
        get_settings.cache_clear()
    # request-level limits
    assert client.post(f"{API}/persons/{p.id}/images", headers=operator_headers).status_code == 422
    six = [make_image(100 + i) for i in range(6)]
    assert _up(client, operator_headers, p, *six).status_code == 422


def test_image_limit_409(client, operator_headers, make_person, db, fake_engine, fake_store):
    p = make_person("S1")
    assert (
        _up(client, operator_headers, p, *[make_image(20 + i) for i in range(4)]).json()[
            "image_count"
        ]
        == 4
    )
    r = _up(client, operator_headers, p, make_image(30), make_image(31))
    assert r.status_code == 409 and r.json()["error"]["code"] == "IMAGE_LIMIT"
    assert len(db.scalars(select(PersonImage)).all()) == 4
    # one more fits; and a duplicate does not count against the limit
    assert _up(client, operator_headers, p, make_image(30), make_image(20)).status_code == 200


def test_possible_duplicate_identity(
    client, operator_headers, make_person, fake_engine, fake_store
):
    a, b = make_person("S1", "A"), make_person("S2", "B")
    img = make_image(50)
    assert _up(client, operator_headers, a, img).json()["results"][0]["status"] == "enrolled"
    # the very same face under another person is refused by default ...
    r = _up(client, operator_headers, b, img).json()["results"][0]
    assert r["status"] == "failed" and r["reason"] == "POSSIBLE_DUPLICATE_IDENTITY"
    assert r["possible_duplicate_identity"]["person_code"] == "S1"
    # ... and only enrolled (still flagged) with an explicit force flag
    r = client.post(
        f"{API}/persons/{b.id}/images?force=true",
        files=[("files", ("a.jpg", img, "image/jpeg"))],
        headers=operator_headers,
    ).json()["results"][0]
    assert r["status"] == "enrolled"
    assert r["possible_duplicate_identity"]["person_code"] == "S1"
    assert r["possible_duplicate_identity"]["confidence"] >= 0.8


def test_engine_down_reports_per_file(
    client, operator_headers, make_person, db, fake_engine, fake_store
):
    p = make_person("S1")
    fake_engine.down = True
    r = _up(client, operator_headers, p, make_image(60)).json()
    assert r["results"][0] == {
        **r["results"][0],
        "status": "failed",
        "reason": "ENGINE_UNAVAILABLE",
    }
    assert not db.scalars(select(PersonImage)).all() and not fake_store.objects


def test_rbac_and_404(
    client, viewer_headers, operator_headers, make_person, fake_engine, fake_store
):
    p = make_person("S1")
    assert _up(client, viewer_headers, p, make_image(70)).status_code == 403
    missing = type("P", (), {"id": "00000000-0000-0000-0000-000000000000"})()
    assert _up(client, operator_headers, missing, make_image(70)).status_code == 404


def test_list_get_delete_image(
    client, viewer_headers, operator_headers, make_person, db, fake_engine, fake_store
):
    p = make_person("S1")
    _up(client, operator_headers, p, make_image(80), names=["me.jpg"])
    imgs = client.get(f"{API}/persons/{p.id}/images", headers=viewer_headers).json()
    assert len(imgs) == 1 and imgs[0]["original_filename"] == "me.jpg"
    f = client.get(imgs[0]["url"], headers=viewer_headers)
    assert f.status_code == 200 and f.headers["cache-control"] == "private, no-store"
    assert f.headers["content-type"] == "image/jpeg"
    assert client.get(imgs[0]["url"]).status_code == 401
    assert (
        client.delete(
            f"{API}{imgs[0]['url'].removeprefix('/api/v1').removesuffix('/file')}",
            headers=viewer_headers,
        ).status_code
        == 403
    )
    d = client.delete(f"{API}/persons/{p.id}/images/{imgs[0]['id']}", headers=operator_headers)
    assert d.status_code == 204
    assert not fake_store.objects and not fake_engine.faces
    assert client.get(f"{API}/persons/{p.id}", headers=viewer_headers).json()["image_count"] == 0
    assert (
        client.delete(
            f"{API}/persons/{p.id}/images/{imgs[0]['id']}", headers=operator_headers
        ).status_code
        == 404
    )
    # after deletion the same file can be enrolled again
    assert (
        _up(client, operator_headers, p, make_image(80)).json()["results"][0]["status"]
        == "enrolled"
    )


# ---- bulk -------------------------------------------------------------------------------
def test_parse_folder_name():
    assert svc.parse_folder_name("S1001_Asha_Patel") == ("S1001", "Asha Patel")
    assert svc.parse_folder_name("T7_Dr_A_Rao") == ("T7", "Dr A Rao")
    assert svc.parse_folder_name("S5") == ("S5", "S5")
    assert svc.parse_folder_name("S5_") == ("S5", "S5")


def _tree(tmp_path):
    for role, folder, n, base in (
        ("students", "S1001_Asha_Patel", 2, 1000),
        ("students", "S1002_Bilal_Khan", 7, 1100),
        ("teachers", "T01_Dr_Rao", 1, 1200),
    ):
        d = tmp_path / role / folder
        d.mkdir(parents=True)
        for i in range(n):
            (d / f"{i:02d}.jpg").write_bytes(make_image(base + i))
    bad = tmp_path / "students" / "S1003_No_Face"
    bad.mkdir()
    (bad / "a.jpg").write_bytes(make_image(9999, faces=0))
    (tmp_path / "students" / "S1001_Asha_Patel" / "notes.txt").write_text("ignored")
    return tmp_path


def test_bulk_import_server_path(
    client, admin_headers, operator_headers, tmp_path, db, fake_engine, fake_store, monkeypatch
):
    root = _tree(tmp_path)
    monkeypatch.setenv("ENROLLMENT_ROOT", str(root))
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        assert (
            client.post(
                f"{API}/enrollment/bulk", json={"root_path": str(root)}, headers=operator_headers
            ).status_code
            == 403
        )
        r = client.post(
            f"{API}/enrollment/bulk",
            json={"root_path": str(root), "consent_reference": "F-1"},
            headers=admin_headers,
        )
        assert r.status_code == 200, r.text
        rep = r.json()
        assert rep["persons_created"] == 4 and rep["persons_existing"] == 0
        assert rep["images_enrolled"] == 2 + 5 + 1
        assert rep["images_skipped_limit"] == 2
        assert rep["images_failed"] == [
            {"path": "students/S1003_No_Face/a.jpg", "reason": "NO_FACE_DETECTED"}
        ]
        p = db.scalars(select(Person).where(Person.person_code == "S1001")).one()
        assert p.name == "Asha Patel" and p.role == "student"
        assert db.scalars(select(Person).where(Person.person_code == "T01")).one().role == "teacher"

        # idempotent re-run
        rep2 = client.post(
            f"{API}/enrollment/bulk",
            json={"root_path": str(root), "consent_reference": "F-1"},
            headers=admin_headers,
        ).json()
        assert rep2["persons_created"] == 0 and rep2["persons_existing"] == 4
        assert rep2["images_enrolled"] == 0 and rep2["images_duplicate"] == 8

        # path traversal / outside the allowlisted root
        bad = client.post(
            f"{API}/enrollment/bulk", json={"root_path": str(root.parent)}, headers=admin_headers
        )
        assert bad.status_code == 403
        bad = client.post(
            f"{API}/enrollment/bulk", json={"root_path": "/etc"}, headers=admin_headers
        )
        assert bad.status_code == 403
    finally:
        monkeypatch.delenv("ENROLLMENT_ROOT")
        get_settings.cache_clear()


def test_bulk_import_zip(client, admin_headers, fake_engine, fake_store):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("students/S77_Zed_Zee/a.jpg", make_image(777))
        zf.writestr("students/S77_Zed_Zee/readme.txt", "x")
        zf.writestr("other/ignored/b.jpg", make_image(778))
    r = client.post(
        f"{API}/enrollment/bulk",
        files={"archive": ("e.zip", buf.getvalue(), "application/zip")},
        data={"consent_reference": "F-1"},
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["persons_created"] == 1 and r.json()["images_enrolled"] == 1

    evil = io.BytesIO()
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("students/../../etc/x_y/a.jpg", b"x")
    r = client.post(
        f"{API}/enrollment/bulk",
        files={"archive": ("e.zip", evil.getvalue(), "application/zip")},
        headers=admin_headers,
    )
    assert r.status_code == 422
    r = client.post(
        f"{API}/enrollment/bulk",
        files={"archive": ("e.zip", b"nope", "application/zip")},
        headers=admin_headers,
    )
    assert r.status_code == 422


def test_bulk_strict_refuses_duplicate_identity(db, tmp_path, fake_engine, fake_store):
    shared = make_image(4242)
    for folder in ("S1_A", "S2_B"):
        d = tmp_path / "students" / folder
        d.mkdir(parents=True)
        (d / "a.jpg").write_bytes(shared)
    folders = svc.scan_root(tmp_path)
    rep = svc.bulk_import(db, folders, actor=None, strict=True, consent_reference="F-1")
    assert rep["images_enrolled"] == 1
    assert rep["images_failed"] == [
        {"path": "students/S2_B/a.jpg", "reason": "POSSIBLE_DUPLICATE_IDENTITY"}
    ]
    assert rep["possible_duplicate_identities"][0]["other_person_code"] == "S1"


def test_bulk_invalid_code_and_cap(db, tmp_path, fake_engine, fake_store):
    d = tmp_path / "students" / "bad!code_Name"
    d.mkdir(parents=True)
    (d / "a.jpg").write_bytes(make_image(1))
    rep = svc.bulk_import(db, svc.scan_root(tmp_path), actor=None, consent_reference="F-1")
    assert (
        rep["images_failed"][0]["reason"] == "INVALID_PERSON_CODE" and rep["persons_created"] == 0
    )
    import pytest

    from app.core.errors import APIError

    with pytest.raises(APIError) as e:
        svc.bulk_import(
            db, svc.scan_root(tmp_path), actor=None, max_images=0, consent_reference="F-1"
        )
    assert e.value.status_code == 413


def test_reindex(client, admin_headers, operator_headers, make_person, db, fake_engine, fake_store):
    p = make_person("S1")
    _up(client, operator_headers, p, make_image(90), make_image(91))
    first_ids = set(fake_engine.faces)
    r = client.post(f"{API}/enrollment/reindex", headers=admin_headers)
    assert r.json() == {"reindexed": 2, "failed": 0}
    assert set(fake_engine.faces).isdisjoint(first_ids) and len(fake_engine.faces) == 2
    ids = {i.engine_face_id for i in db.scalars(select(PersonImage)).all()}
    assert ids == set(fake_engine.faces)
    # missing object in storage counts as failed, others still processed
    key = db.scalars(select(PersonImage)).first().storage_key
    fake_store.objects.pop(key)
    assert client.post(f"{API}/enrollment/reindex", headers=admin_headers).json() == {
        "reindexed": 1,
        "failed": 1,
    }
    assert client.post(f"{API}/enrollment/reindex", headers=operator_headers).status_code == 403


def test_scan_zip_strips_single_wrapper_dir():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("enroll/students/S1_Asha_Patel/a.jpg", b"x")
        zf.writestr("enroll/teachers/T1_Dr_Rao/b.png", b"y")
        zf.writestr("__MACOSX/enroll/._x", b"z")
    folders = svc.scan_zip(zipfile.ZipFile(io.BytesIO(buf.getvalue())))
    assert {(f.role, f.code) for f in folders} == {("student", "S1"), ("teacher", "T1")}
    buf2 = io.BytesIO()
    with zipfile.ZipFile(buf2, "w") as zf:
        zf.writestr("students/S2_B/a.jpg", b"x")
    assert [f.code for f in svc.scan_zip(zipfile.ZipFile(io.BytesIO(buf2.getvalue())))] == ["S2"]


# ---- consent enforcement ----------------------------------------------------------------
def test_consent_required_for_create_and_enroll(
    client, operator_headers, make_person, db, fake_engine, fake_store
):
    body = {"person_code": "S50", "name": "No Consent", "role": "student"}
    r = client.post(f"{API}/persons", json=body, headers=operator_headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "CONSENT_REQUIRED"
    assert db.scalars(select(Person).where(Person.person_code == "S50")).first() is None
    # reference alone records consent timestamp
    r = client.post(
        f"{API}/persons", json={**body, "consent_reference": "FORM-9"}, headers=operator_headers
    )
    assert r.status_code == 201 and r.json()["consent_recorded_at"] is not None
    # legacy person without consent cannot get photos until consent is recorded
    legacy = make_person("S51", consent_recorded_at=None)
    r = _up(client, operator_headers, legacy, make_image(51))
    assert r.status_code == 422 and r.json()["error"]["code"] == "CONSENT_REQUIRED"
    r = client.patch(
        f"{API}/persons/{legacy.id}",
        json={"consent_reference": "FORM-10", "consent_recorded_at": "2026-01-01T00:00:00Z"},
        headers=operator_headers,
    )
    assert r.status_code == 200
    assert _up(client, operator_headers, legacy, make_image(51)).status_code == 200


def test_bulk_requires_consent_reference(db, tmp_path, fake_engine, fake_store):
    import pytest

    from app.core.errors import APIError

    d = tmp_path / "students" / "S1_A"
    d.mkdir(parents=True)
    (d / "a.jpg").write_bytes(make_image(1))
    with pytest.raises(APIError) as e:
        svc.bulk_import(db, svc.scan_root(tmp_path), actor=None)
    assert e.value.status_code == 422 and e.value.code == "CONSENT_REQUIRED"
