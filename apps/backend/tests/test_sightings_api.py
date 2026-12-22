from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.models import AuditLog, Sighting
from app.services.storage import get_storage

BASE = datetime.now(UTC) - timedelta(hours=2)


@pytest.fixture
def seeded(db, make_person, make_camera):
    asha = make_person(code="S1", name="Asha Rao", role="student")
    prof = make_person(code="T1", name="Prof Mehta", role="teacher")
    gate = make_camera(name="Gate Cam", location="Main Gate")
    lib = make_camera(name="Lib Cam", location="Library")
    rows = [
        (asha, gate, "identified", 0.95, 0, "cctv_rtsp"),
        (asha, lib, "identified", 0.88, 30, "cctv_rtsp"),
        (prof, lib, "needs_review", 0.70, 60, "cctv_rtsp"),
        (None, gate, "unknown", 0.20, 90, "cctv_rtsp"),
        (asha, None, "identified", 0.90, 120, "mobile_camera"),
    ]
    out = []
    for i, (p, c, st, conf, off, src) in enumerate(rows):
        s = Sighting(
            person_id=p.id if p else None,
            camera_id=c.id if c else None,
            location_text=c.location if c else "Canteen",
            source=src,
            status=st,
            seen_at=BASE + timedelta(minutes=off),
            last_seen_at=BASE + timedelta(minutes=off),
            confidence=conf,
            engine="opencv_sface",
            snapshot_path=f"snapshots/test/{i}.jpg",
        )
        db.add(s)
        out.append(s)
    db.commit()
    return {"asha": asha, "prof": prof, "gate": gate, "lib": lib, "s": out}


def get(client, h, **params):
    r = client.get("/api/v1/sightings", headers=h, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_list_default_order_and_shape(client, viewer_headers, seeded):
    b = get(client, viewer_headers)
    assert b["total"] == 5 and b["limit"] == 50 and b["offset"] == 0
    ts = [i["seen_at"] for i in b["items"]]
    assert ts == sorted(ts, reverse=True)
    first = b["items"][0]
    assert first["location"] == "Canteen" and first["camera_id"] is None
    assert first["snapshot_url"].startswith("/api/v1/snapshots/")
    assert first["person"]["name"] == "Asha Rao"


def test_filters(client, viewer_headers, seeded):
    a = seeded
    assert get(client, viewer_headers, person_id=str(a["asha"].id))["total"] == 3
    assert get(client, viewer_headers, role="teacher")["total"] == 1
    assert get(client, viewer_headers, camera_id=str(a["lib"].id))["total"] == 2
    assert get(client, viewer_headers, source="mobile_camera")["total"] == 1
    assert get(client, viewer_headers, status="needs_review,unknown")["total"] == 2
    assert get(client, viewer_headers, min_confidence=0.9)["total"] == 2
    assert get(client, viewer_headers, max_confidence=0.5)["total"] == 1
    assert get(client, viewer_headers, q="mehta")["total"] == 1
    assert get(client, viewer_headers, q="library")["total"] == 2
    frm = (BASE + timedelta(minutes=45)).isoformat()
    to = (BASE + timedelta(minutes=100)).isoformat()
    assert get(client, viewer_headers, **{"from": frm, "to": to})["total"] == 2
    assert get(client, viewer_headers, sort="confidence:asc")["items"][0]["confidence"] == 0.2


def test_pagination(client, viewer_headers, seeded):
    p1 = get(client, viewer_headers, limit=2, offset=0)
    p2 = get(client, viewer_headers, limit=2, offset=4)
    assert len(p1["items"]) == 2 and p1["total"] == 5 and len(p2["items"]) == 1


def test_validation_and_rbac(client, viewer_headers, seeded):
    assert (
        client.get(
            "/api/v1/sightings", params={"status": "bogus"}, headers=viewer_headers
        ).status_code
        == 422
    )
    assert (
        client.get("/api/v1/sightings", params={"limit": 999}, headers=viewer_headers).status_code
        == 422
    )
    assert client.get("/api/v1/sightings", headers={}).status_code == 401


def test_detail_and_404(client, viewer_headers, seeded):
    sid = seeded["s"][0].id
    assert client.get(f"/api/v1/sightings/{sid}", headers=viewer_headers).json()["id"] == str(sid)
    import uuid

    assert (
        client.get(f"/api/v1/sightings/{uuid.uuid4()}", headers=viewer_headers).status_code == 404
    )


def test_live_since_and_dedup_resurfacing(client, viewer_headers, seeded, db):
    r = client.get("/api/v1/sightings/live", headers=viewer_headers, params={"limit": 2}).json()
    assert len(r["items"]) == 2 and r["server_time"]
    since = (BASE + timedelta(minutes=100)).isoformat()
    r = client.get("/api/v1/sightings/live", headers=viewer_headers, params={"since": since}).json()
    assert len(r["items"]) == 1
    # a dedup update (last_seen_at moves forward) resurfaces an old sighting
    s = seeded["s"][0]
    s.last_seen_at = BASE + timedelta(minutes=110)
    db.commit()
    r = client.get("/api/v1/sightings/live", headers=viewer_headers, params={"since": since}).json()
    assert {i["id"] for i in r["items"]} == {str(s.id), str(seeded["s"][4].id)}


# ---------------------------------------------------------------- snapshots
def test_snapshot_served_with_no_store(client, viewer_headers, seeded):
    s = seeded["s"][0]
    get_storage().put(s.snapshot_path, b"\xff\xd8jpegdata")
    r = client.get(f"/api/v1/snapshots/{s.id}", headers=viewer_headers)
    assert r.status_code == 200 and r.content == b"\xff\xd8jpegdata"
    assert r.headers["content-type"] == "image/jpeg"
    assert "no-store" in r.headers["cache-control"] and "private" in r.headers["cache-control"]


def test_snapshot_auth_and_missing(client, viewer_headers, seeded):
    s = seeded["s"][1]
    assert client.get(f"/api/v1/snapshots/{s.id}").status_code == 401
    assert (
        client.get(f"/api/v1/snapshots/{s.id}", headers=viewer_headers).status_code == 404
    )  # object purged
    import uuid

    assert (
        client.get(f"/api/v1/snapshots/{uuid.uuid4()}", headers=viewer_headers).status_code == 404
    )


# ---------------------------------------------------------------- review
def test_review_queue_lists_review_and_unknown(client, operator_headers, viewer_headers, seeded):
    r = client.get("/api/v1/review", headers=operator_headers)
    assert r.status_code == 200
    b = r.json()
    assert b["total"] == 2 and {i["status"] for i in b["items"]} == {"needs_review", "unknown"}
    assert client.get("/api/v1/review", headers=viewer_headers).status_code == 403
    only = client.get(
        "/api/v1/review", headers=operator_headers, params={"status": "unknown"}
    ).json()
    assert only["total"] == 1
    assert (
        client.get(
            "/api/v1/review", headers=operator_headers, params={"status": "identified"}
        ).status_code
        == 422
    )


def test_review_candidates_from_top_candidates(client, operator_headers, seeded, db):
    s = seeded["s"][2]
    s.bbox_json = {"top_candidates": [{"person_id": str(seeded["prof"].id), "confidence": 0.7}]}
    db.commit()
    items = client.get(
        "/api/v1/review", headers=operator_headers, params={"status": "needs_review"}
    ).json()["items"]
    assert items[0]["candidates"][0]["name"] == "Prof Mehta"


def audits(db, action):
    return db.execute(select(AuditLog).where(AuditLog.action == action)).scalars().all()


def test_confirm(client, operator_headers, seeded, db, operator_user):
    s = seeded["s"][2]
    r = client.post(f"/api/v1/review/{s.id}/confirm", headers=operator_headers, json={"note": "ok"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["status"] == "confirmed" and b["person"]["id"] == str(seeded["prof"].id)
    assert (
        b["review_note"] == "ok" and b["reviewed_by"] == str(operator_user.id) and b["reviewed_at"]
    )
    assert len(audits(db, "review.confirm")) == 1
    # second action on an already reviewed sighting
    r = client.post(f"/api/v1/review/{s.id}/confirm", headers=operator_headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "ALREADY_REVIEWED"


def test_confirm_only_valid_for_needs_review(client, operator_headers, seeded):
    unknown = seeded["s"][3]
    assert (
        client.post(f"/api/v1/review/{unknown.id}/confirm", headers=operator_headers).status_code
        == 409
    )
    ident = seeded["s"][0]
    assert (
        client.post(f"/api/v1/review/{ident.id}/reject", headers=operator_headers).status_code
        == 409
    )


def test_reassign_unknown_to_person(client, operator_headers, seeded, db):
    s = seeded["s"][3]
    r = client.post(
        f"/api/v1/review/{s.id}/reassign",
        headers=operator_headers,
        json={"person_id": str(seeded["asha"].id)},
    )
    assert r.status_code == 200
    b = r.json()
    assert b["status"] == "confirmed" and b["person"]["person_code"] == "S1"
    assert len(audits(db, "review.reassign")) == 1


def test_reassign_to_missing_or_inactive_person(client, operator_headers, seeded, make_person):
    import uuid

    s = seeded["s"][2]
    bad = client.post(
        f"/api/v1/review/{s.id}/reassign",
        headers=operator_headers,
        json={"person_id": str(uuid.uuid4())},
    )
    assert bad.status_code == 404
    inactive = make_person(status="inactive")
    r = client.post(
        f"/api/v1/review/{s.id}/reassign",
        headers=operator_headers,
        json={"person_id": str(inactive.id)},
    )
    assert r.status_code == 404
    assert (
        client.post(
            f"/api/v1/review/{s.id}/reassign", headers=operator_headers, json={}
        ).status_code
        == 422
    )


def test_reject_clears_person_keeps_previous(client, operator_headers, seeded, db):
    s = seeded["s"][2]
    r = client.post(
        f"/api/v1/review/{s.id}/reject", headers=operator_headers, json={"note": "wrong"}
    )
    b = r.json()
    assert b["status"] == "rejected" and b["person"] is None
    assert b["bbox"]["review"]["previous_person_id"] == str(seeded["prof"].id)
    assert len(audits(db, "review.reject")) == 1
    # rejected sightings leave the queue and the live feed
    assert client.get("/api/v1/review", headers=operator_headers).json()["total"] == 1
    live = client.get("/api/v1/sightings/live", headers=operator_headers).json()["items"]
    assert str(s.id) not in {i["id"] for i in live}


def test_review_actions_need_operator(client, viewer_headers, seeded):
    s = seeded["s"][2]
    assert client.post(f"/api/v1/review/{s.id}/confirm", headers=viewer_headers).status_code == 403


def test_q_filter_escapes_like_wildcards(client, viewer_headers):
    for q in ("%", "_", "\\"):
        r = client.get("/api/v1/sightings", params={"q": q}, headers=viewer_headers)
        assert r.status_code == 200 and r.json()["total"] == 0
