import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

import app.services.recognize as rec_mod
from app.models import RecognitionEventRaw, Sighting
from app.recognition.base import BBox, DetectedFace, EngineError
from tests.fakes import FakeEngine, noisy_jpeg


@pytest.fixture
def fake(monkeypatch):
    eng = FakeEngine()
    monkeypatch.setattr(rec_mod, "get_engine", lambda settings=None: eng)
    return eng


def post(client, headers, data=None, image=None, **form):
    files = {"image": ("f.jpg", image or noisy_jpeg(), "image/jpeg")}
    return client.post("/api/v1/recognize", headers=headers, files=files, data=data or form)


def test_known_person_identified(client, operator_headers, make_person, fake):
    p = make_person(code="S1001", name="Asha Rao", department="CS")
    fake.set("S1001", 0.93)
    r = post(client, operator_headers, location="Library")
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["status"] == "identified" and b["display"] == "Identified"
    assert b["person"]["name"] == "Asha Rao" and b["person"]["person_code"] == "S1001"
    assert b["confidence"] == 0.93 and b["location"] == "Library" and b["source"] == "mobile_camera"
    assert b["bbox"] == {"x": 40, "y": 40, "w": 200, "h": 200}
    assert b["faces_detected"] == 1 and b["deduplicated"] is False
    assert b["candidates"][0]["person_id"] == str(p.id)


def test_unknown_face_is_unknown_and_logged(client, operator_headers, make_person, db, fake):
    make_person(code="S1")
    fake.set("S1", 0.3)
    b = post(client, operator_headers, location="Gate").json()
    assert b["status"] == "unknown" and b["display"] == "Unknown" and b["person"] is None
    s = db.execute(select(Sighting)).scalar_one()
    assert s.person_id is None and s.status == "unknown" and s.location_text == "Gate"
    assert s.snapshot_path  # face crop stored for audit


def test_low_confidence_needs_review_display(client, operator_headers, make_person, fake):
    make_person(code="S2", name="Ravi")
    fake.set("S2", 0.7)
    b = post(client, operator_headers, location="Gate").json()
    assert b["status"] == "needs_review" and b["display"] == "Unknown / Needs review"
    assert b["person"]["name"] == "Ravi"  # provisional


def test_camera_id_sets_location(client, operator_headers, make_person, make_camera, fake):
    make_person(code="S3")
    cam = make_camera(location="Main Gate", kind="mobile")
    fake.set("S3", 0.9)
    b = post(client, operator_headers, camera_id=str(cam.id)).json()
    assert b["camera_id"] == str(cam.id) and b["location"] == "Main Gate"


def test_mobile_upload_naming_cctv_camera_is_not_attributed_to_it(
    client, operator_headers, make_person, make_camera, fake
):
    make_person(code="S4")
    cam = make_camera(location="Library", kind="cctv")
    fake.set("S4", 0.9)
    b = post(client, operator_headers, camera_id=str(cam.id)).json()
    assert b["camera_id"] is None and b["location"] == "Library" and b["source"] == "mobile_camera"


def test_unknown_camera_404_and_missing_place_422(client, operator_headers, fake):
    import uuid

    fake.set(None, 0)
    assert post(client, operator_headers, camera_id=str(uuid.uuid4())).status_code == 404
    r = post(client, operator_headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_no_face(client, operator_headers, fake):
    fake.faces = []
    r = post(client, operator_headers, location="x")
    assert r.status_code == 422 and r.json()["error"]["code"] == "NO_FACE_DETECTED"


def test_face_too_small_and_blurry(client, operator_headers, fake):
    fake.faces = [(DetectedFace(BBox(10, 10, 30, 30), 0.9), [])]
    r = post(client, operator_headers, location="x")
    assert r.json()["error"]["code"] == "FACE_TOO_SMALL"
    fake.set(None, 0)
    flat = _flat_jpeg()
    r = post(client, operator_headers, image=flat, location="x")
    assert r.status_code == 422 and r.json()["error"]["code"] == "FACE_TOO_BLURRY"


def _flat_jpeg():
    import cv2
    import numpy as np

    ok, buf = cv2.imencode(".jpg", np.full((320, 320, 3), 128, np.uint8))
    return buf.tobytes()


def test_multiple_faces_uses_largest(client, operator_headers, make_person, fake):
    make_person(code="BIG")
    small = (DetectedFace(BBox(0, 0, 70, 70), 0.9), [])
    from app.recognition.base import Candidate

    big = (DetectedFace(BBox(60, 60, 220, 220), 0.9), [Candidate("BIG", 0.9, 0.9)])
    fake.faces = [small, big]
    b = post(client, operator_headers, location="x").json()
    assert b["faces_detected"] == 2 and b["person"]["person_code"] == "BIG"


def test_validation_of_upload(client, operator_headers, fake):
    fake.set(None, 0)
    r = client.post(
        "/api/v1/recognize",
        headers=operator_headers,
        files={"image": ("f.gif", b"GIF89a", "image/gif")},
        data={"location": "x"},
    )
    assert r.status_code == 415
    r = client.post(
        "/api/v1/recognize",
        headers=operator_headers,
        files={"image": ("f.jpg", b"not an image", "image/jpeg")},
        data={"location": "x"},
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_IMAGE"
    r = client.post(
        "/api/v1/recognize",
        headers=operator_headers,
        files={"image": ("f.jpg", b"0" * (9 * 1024 * 1024), "image/jpeg")},
        data={"location": "x"},
    )
    assert r.status_code == 413


def test_engine_failure_is_503(client, operator_headers, fake):
    fake.error = EngineError("boom")
    r = post(client, operator_headers, location="x")
    assert r.status_code == 503 and r.json()["error"]["code"] == "ENGINE_UNAVAILABLE"


def test_auth_and_rbac(client, viewer_headers, fake):
    fake.set(None, 0)
    assert post(client, {}, location="x").status_code == 401
    assert post(client, viewer_headers, location="x").status_code == 403


def test_repeat_same_person_same_place_is_deduplicated(
    client, operator_headers, make_person, db, fake
):
    make_person(code="S9")
    fake.set("S9", 0.9)
    a = post(client, operator_headers, location="Lab").json()
    b = post(client, operator_headers, location="Lab").json()
    assert b["deduplicated"] is True and b["sighting_id"] == a["sighting_id"]
    assert len(db.execute(select(Sighting)).scalars().all()) == 1
    assert len(db.execute(select(RecognitionEventRaw)).scalars().all()) == 2


def test_mobile_unknown_never_dedups(client, operator_headers, db, fake):
    fake.set(None, 0)
    a = post(client, operator_headers, location="Lab").json()
    b = post(client, operator_headers, location="Lab").json()
    assert a["sighting_id"] != b["sighting_id"]


def test_rate_limit(client, operator_headers, fake, monkeypatch):
    from app.core.config import get_settings
    from app.core.ratelimit import limiter

    monkeypatch.setenv("RATE_LIMIT_RECOGNIZE", "2/minute")
    get_settings.cache_clear()
    limiter.reset()
    try:
        fake.set(None, 0)
        codes = [post(client, operator_headers, location="x").status_code for _ in range(3)]
        assert codes == [200, 200, 429]
    finally:
        monkeypatch.delenv("RATE_LIMIT_RECOGNIZE")
        get_settings.cache_clear()
        limiter.reset()


# ---------------------------------------------------------------- internal worker ingest
def crop_post(client, headers, meta, crop=None):
    return client.post(
        "/api/v1/internal/recognize-crop",
        headers=headers,
        files={"crop": ("c.jpg", crop or noisy_jpeg(160, 160), "image/jpeg")},
        data={"meta": json.dumps(meta)},
    )


def test_internal_requires_service_token(client, operator_headers, fake):
    meta = {"camera_id": "00000000-0000-0000-0000-000000000000"}
    assert crop_post(client, {}, meta).status_code == 401
    assert crop_post(client, operator_headers, meta).status_code == 401  # user JWT is not enough


def test_internal_crop_flow_and_dedup(client, service_headers, make_person, make_camera, db, fake):
    p = make_person(code="T1", name="Prof X", role="teacher")
    cam = make_camera(location="Corridor")
    fake.set("T1", 0.9, BBox(5, 5, 120, 120))
    ts = datetime.now(UTC) - timedelta(seconds=10)
    meta = {
        "camera_id": str(cam.id),
        "track_id": f"{cam.id}:7",
        "bbox": {"x": 500, "y": 200, "w": 90, "h": 100},
        "frame_ts": ts.isoformat(),
        "frame_size": [1280, 720],
        "quality": {"blur": 150.0, "face_size": 90, "det_score": 0.9},
    }
    r = crop_post(client, service_headers, meta)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["status"] == "identified" and b["source"] == "cctv_rtsp"
    assert b["location"] == "Corridor" and b["person"]["id"] == str(p.id)
    assert b["bbox"] == {"x": 500, "y": 200, "w": 90, "h": 100}  # source-frame bbox, not crop-local
    meta["frame_ts"] = (ts + timedelta(seconds=5)).isoformat()
    b2 = crop_post(client, service_headers, meta).json()
    assert b2["deduplicated"] is True and b2["sighting_id"] == b["sighting_id"]
    s = db.get(Sighting, uuid.UUID(b["sighting_id"]))
    assert s.hit_count == 2 and s.seen_at == ts


def test_internal_bad_meta_and_unknown_camera(client, service_headers, make_camera, fake):
    fake.set(None, 0)
    r = client.post(
        "/api/v1/internal/recognize-crop",
        headers=service_headers,
        files={"crop": ("c.jpg", noisy_jpeg(), "image/jpeg")},
        data={"meta": "{nope"},
    )
    assert r.status_code == 422
    r = crop_post(client, service_headers, {"camera_id": "00000000-0000-0000-0000-000000000000"})
    assert r.status_code == 404


def test_internal_cameras_and_heartbeat(client, service_headers, make_camera, db):
    a = make_camera(rtsp_url="rtsp://u:p@host/stream", config_json={"loop": True})
    make_camera(rtsp_url="rtsp://off/x", active=False)
    make_camera(kind="mobile")  # no rtsp_url: not ingestable
    r = client.get("/api/v1/internal/cameras", headers=service_headers)
    cams = r.json()["cameras"]
    assert [c["id"] for c in cams] == [str(a.id)]
    assert cams[0]["rtsp_url"] == "rtsp://u:p@host/stream" and cams[0]["config"] == {"loop": True}
    hb = {"status": "online", "fps": 1.9, "last_frame_at": "2026-01-05T09:00:00Z"}
    assert (
        client.post(
            f"/api/v1/internal/cameras/{a.id}/heartbeat", headers=service_headers, json=hb
        ).status_code
        == 204
    )
    db.refresh(a)
    assert a.status == "online" and a.fps == 1.9 and a.last_heartbeat_at is not None
    bad = client.post(
        f"/api/v1/internal/cameras/{a.id}/heartbeat",
        headers=service_headers,
        json={"status": "weird"},
    )
    assert bad.status_code == 422
