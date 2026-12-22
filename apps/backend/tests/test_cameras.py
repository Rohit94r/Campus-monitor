# ruff: noqa: F811
"""Cameras: CRUD, validation, URL masking, status/heartbeat."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import AuditLog, Sighting
from app.schemas.cameras import HeartbeatIn
from app.services import cameras as svc

API = "/api/v1"
URL = "rtsp://user:s3cret@10.0.0.5:554/stream1?token=abc"


def _create(client, headers, **kw):
    body = {"camera_code": "CAM-1", "name": "Gate", "location": "Main Gate", "rtsp_url": URL, **kw}
    return client.post(f"{API}/cameras", json=body, headers=headers)


def test_create_mask_and_rbac(client, admin_headers, operator_headers, viewer_headers, db):
    r = _create(client, operator_headers)
    assert r.status_code == 201, r.text
    # operator is not admin => masked even in the create response
    assert r.json()["rtsp_url"] == "rtsp://***@10.0.0.5:554/stream1?***"
    cid = r.json()["id"]
    assert "s3cret" not in client.get(f"{API}/cameras", headers=viewer_headers).text
    assert "s3cret" not in client.get(f"{API}/cameras/{cid}", headers=operator_headers).text
    assert client.get(f"{API}/cameras/{cid}", headers=admin_headers).json()["rtsp_url"] == URL
    assert _create(client, viewer_headers, camera_code="X").status_code == 403
    assert _create(client, operator_headers).status_code == 409  # duplicate code
    # credentials never reach the audit trail
    for entry in db.scalars(select(AuditLog)).all():
        assert "s3cret" not in str(entry.details)


def test_validation(client, operator_headers):
    for url in (
        "ftp://x/y",
        "rtsp:///nohost",
        "file:///etc/passwd",
        "/etc/passwd",
        "/data/mock-videos/../../etc/x",
    ):
        r = _create(client, operator_headers, rtsp_url=url, camera_code=f"C{abs(hash(url)) % 9999}")
        assert r.status_code == 422, url
    ok = _create(
        client, operator_headers, rtsp_url="file:///data/mock-videos/gate.mp4", camera_code="OK1"
    )
    assert ok.status_code == 201
    assert (
        _create(
            client, operator_headers, rtsp_url="/data/mock-videos/a.mp4", camera_code="OK2"
        ).status_code
        == 201
    )
    r = _create(client, operator_headers, camera_code="OK3", config={"bogus": 1})
    assert r.status_code == 422
    r = _create(
        client, operator_headers, camera_code="OK4", config={"frame_sample_rate": 2, "loop": True}
    )
    assert r.status_code == 201 and r.json()["config"] == {"frame_sample_rate": 2.0, "loop": True}
    assert _create(client, operator_headers, camera_code="M1", kind="mobile").status_code == 422
    r = _create(client, operator_headers, camera_code="M2", kind="mobile", rtsp_url=None)
    assert r.status_code == 201
    assert _create(client, operator_headers, camera_code="bad code").status_code == 422


def test_update_delete_and_filters(client, admin_headers, operator_headers, db):
    cid = _create(client, operator_headers).json()["id"]
    r = client.patch(
        f"{API}/cameras/{cid}",
        json={"active": False, "location": "Gate 2"},
        headers=operator_headers,
    )
    assert r.status_code == 200 and r.json()["active"] is False and r.json()["location"] == "Gate 2"
    assert client.get(f"{API}/cameras?active=true", headers=operator_headers).json() == []
    assert (
        len(client.get(f"{API}/cameras?active=false&kind=cctv", headers=operator_headers).json())
        == 1
    )
    r = client.patch(f"{API}/cameras/{cid}", json={"rtsp_url": ""}, headers=operator_headers)
    assert r.json()["rtsp_url"] is None
    assert (
        client.patch(
            f"{API}/cameras/{cid}", json={"camera_code": "Z"}, headers=operator_headers
        ).status_code
        == 422
    )
    assert client.delete(f"{API}/cameras/{cid}", headers=operator_headers).status_code == 403
    assert client.delete(f"{API}/cameras/{cid}", headers=admin_headers).status_code == 204
    assert client.get(f"{API}/cameras/{cid}", headers=admin_headers).status_code == 404
    actions = {a.action for a in db.scalars(select(AuditLog)).all()}
    assert {"camera.create", "camera.update", "camera.delete"} <= actions


def test_status_and_heartbeat(client, viewer_headers, make_camera, make_person, db):
    cam = make_camera("C1", "Gate", "Main Gate", rtsp_url="rtsp://h/s")
    idle = make_camera("C2", "Idle", "Lab", rtsp_url="rtsp://h/t")
    now = datetime.now(UTC)
    p = make_person("S1")
    db.add(
        Sighting(
            person_id=p.id,
            camera_id=cam.id,
            source="cctv_rtsp",
            status="identified",
            seen_at=now,
            last_seen_at=now,
            engine="fake",
        )
    )
    db.commit()
    svc.record_heartbeat(
        db, cam.id, HeartbeatIn(status="online", fps=4.5, last_frame_at=now, frames_processed=10)
    )
    rows = {
        r["camera_code"]: r
        for r in client.get(f"{API}/cameras/status", headers=viewer_headers).json()
    }
    assert rows["C1"]["status"] == "online" and rows["C1"]["fps"] == 4.5
    assert rows["C1"]["sightings_last_hour"] == 1 and rows["C2"]["status"] == "unknown"
    assert client.get(f"{API}/cameras/status").status_code == 401

    # stale heartbeat => offline; error status stores last_error; bogus status coerced
    cam.last_heartbeat_at = now - timedelta(minutes=5)
    db.commit()
    assert svc.effective_status(cam) == "offline"
    svc.record_heartbeat(db, idle.id, HeartbeatIn(status="error", error="connection refused"))
    db.refresh(idle)
    assert idle.status == "error" and idle.last_error == "connection refused"
    svc.record_heartbeat(db, idle.id, HeartbeatIn(status="weird"))
    db.refresh(idle)
    assert idle.status == "unknown" and idle.last_error is None


def test_worker_view_lists_active_with_urls(db, make_camera):
    make_camera("C1", rtsp_url="rtsp://u:p@h/s")
    make_camera("C2", rtsp_url="rtsp://h/t", active=False)
    make_camera("C3", rtsp_url=None)
    make_camera("M1", kind="mobile")
    out = svc.list_active_for_worker(db)
    assert [c["camera_code"] for c in out] == ["C1"]
    assert out[0]["rtsp_url"] == "rtsp://u:p@h/s" and set(out[0]) >= {
        "id",
        "name",
        "location",
        "config",
    }


def test_mask_url():
    assert svc.mask_url("rtsp://a:b@h:554/x") == "rtsp://***@h:554/x"
    assert svc.mask_url("rtsp://h/x") == "rtsp://h/x"
    assert svc.mask_url("/data/mock-videos/a.mp4") == "/data/mock-videos/a.mp4"
    assert svc.mask_url(None) is None
