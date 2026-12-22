# ruff: noqa: F811
"""Stats overview."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.models import Sighting
from app.services import stats as svc
from tests.test_persons_support import fake_engine, fake_store  # noqa: F401

API = "/api/v1"


def _add(db, person, cam, status, ago_minutes=1, location=None):
    t = datetime.now(UTC) - timedelta(minutes=ago_minutes)
    db.add(
        Sighting(
            person_id=person.id if status in ("identified", "needs_review", "confirmed") else None,
            camera_id=cam.id if cam else None,
            location_text=location,
            source="cctv_rtsp",
            status=status,
            seen_at=t,
            last_seen_at=t,
            engine="fake",
        )
    )


def test_overview(client, viewer_headers, make_person, make_camera, db, fake_engine):
    s1, t1 = make_person("S1", role="student"), make_person("T1", role="teacher")
    make_person("S2", role="student", status="inactive")
    gate = make_camera("G", "Gate", "Main Gate", rtsp_url="rtsp://h/g")
    lib = make_camera("L", "Lib", "Library", rtsp_url="rtsp://h/l")
    gate.status, gate.last_heartbeat_at = "online", datetime.now(UTC)
    lib.status, lib.last_heartbeat_at = "online", datetime.now(UTC) - timedelta(minutes=10)  # stale
    for _ in range(3):
        _add(db, s1, gate, "identified")
    _add(db, t1, lib, "confirmed")
    _add(db, s1, gate, "needs_review")
    _add(db, None, lib, "unknown")
    _add(db, None, None, "unknown", location="Cafeteria")
    _add(db, s1, gate, "identified", ago_minutes=60 * 48)  # old: not "today"
    db.commit()

    r = client.get(f"{API}/stats/overview", headers=viewer_headers)
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["persons"] == {"total": 3, "students": 2, "teachers": 1, "active": 2}
    assert o["cameras"] == {"total": 2, "online": 1, "offline": 1}
    sg = o["sightings"]
    day_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    in_today = datetime.now(UTC) - timedelta(minutes=1) >= day_start  # false only just after 00:00
    if in_today:
        assert sg["today"] == 7 and sg["identified_today"] == 4
        assert sg["unknown_today"] == 2 and sg["needs_review_today"] == 1
        assert o["top_cameras"][0] == {"camera_id": str(gate.id), "name": "Gate", "count": 4}
        assert {"location": "Cafeteria", "count": 1} in o["top_locations"]
    assert o["review_queue"] == 3
    assert len(o["hourly"]) == 24 and sum(h["count"] for h in o["hourly"]) >= 6
    assert o["engine"] == {"name": "fake", "ok": True}
    assert client.get(f"{API}/stats/overview").status_code == 401


def test_engine_down_does_not_break_overview(client, viewer_headers, fake_engine):
    fake_engine.down = True
    svc.reset_engine_cache()
    o = client.get(f"{API}/stats/overview", headers=viewer_headers).json()
    assert o["engine"] == {"name": "fake", "ok": False}
