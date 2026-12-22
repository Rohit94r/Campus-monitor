"""enroll -> recognize -> sighting -> timeline -> review, against a live stack."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.integration


def test_health(anon):
    import httpx

    from tests.integration.conftest import BASE

    r = httpx.get(f"{BASE}/health", timeout=10)
    assert r.status_code == 200
    assert r.json()["checks"]["db"] == "ok"


def test_auth_required_and_rbac(anon, viewer, enrolled, manifest, demo_dir):
    assert anon.get("/persons").status_code == 401
    assert viewer.get("/persons").status_code == 200
    probe = demo_dir / manifest["persons"][0]["probes"][0]
    assert viewer.recognize(probe).status_code == 403  # recognize needs operator
    assert viewer.get("/audit").status_code == 403


def test_enrollment_is_idempotent(admin, enrolled, manifest, demo_dir):
    p = manifest["persons"][0]
    person = enrolled[p["person_code"]]
    assert person["image_count"] >= 1
    files = [
        ("files", (f.name, f.read_bytes(), "image/jpeg"))
        for f in sorted((demo_dir / p["folder"]).glob("*.jpg"))
    ]
    r = admin.post(f"/persons/{person['id']}/images", files=files)
    assert r.status_code == 200
    assert {x["status"] for x in r.json()["results"]} <= {"duplicate", "enrolled"}
    assert admin.get(f"/persons/{person['id']}").json()["image_count"] == person["image_count"]
    # duplicate person code -> 409
    dup = admin.post(
        "/persons",
        json={
            "person_code": p["person_code"],
            "name": p["name"],
            "role": p["role"],
            "consent_reference": "DEMO-TEST-ONLY",
        },
    )
    assert dup.status_code == 409


def test_recognize_known_creates_sighting_and_timeline(operator, enrolled, manifest, demo_dir):
    p = manifest["persons"][0]
    person = enrolled[p["person_code"]]
    results = [operator.recognize(demo_dir / rel) for rel in p["probes"]]
    bodies = [r.json() for r in results if r.status_code == 200]
    assert bodies, [r.text for r in results]
    wrong = [
        b for b in bodies
        if b["status"] in ("identified", "confirmed") and b["person"]["person_code"] != p["person_code"]
    ]  # fmt: skip
    assert not wrong, "known person misidentified"
    hits = [b for b in bodies if b["status"] == "identified"]
    assert hits, f"no probe identified: {[b['status'] for b in bodies]}"
    b = hits[0]
    assert b["source"] == "mobile_camera" and b["location"] == "Integration Test"
    assert 0.0 <= b["confidence"] <= 1.0 and b["display"] == "Identified"

    s = operator.get(f"/sightings/{b['sighting_id']}")
    assert s.status_code == 200 and s.json()["person"]["person_code"] == p["person_code"]
    live = operator.get("/sightings", params={"person_id": person["id"], "source": "mobile_camera"})
    assert live.json()["total"] >= 1
    snap = operator.get(f"/snapshots/{b['sighting_id']}")
    assert snap.status_code == 200 and snap.headers["content-type"].startswith("image/")
    assert "no-store" in snap.headers.get("cache-control", "")

    tl = operator.get(f"/persons/{person['id']}/timeline").json()
    assert tl["total"] >= 1
    assert any(
        i["sighting_id"] == b["sighting_id"] or i["source"] == "mobile_camera" for i in tl["items"]
    )
    last = operator.get(f"/persons/{person['id']}/last-seen").json()
    assert last["last_seen"] is not None


def test_repeat_recognize_is_deduplicated(operator, enrolled, manifest, demo_dir):
    p = manifest["persons"][0]
    probe = demo_dir / p["probes"][0]
    first = operator.recognize(probe, location="Integration Dedup").json()
    if first.get("status") != "identified":
        pytest.skip("probe not identified by this engine; dedup applies to identified hits")
    second = operator.recognize(probe, location="Integration Dedup").json()
    assert second["deduplicated"] is True
    assert second["sighting_id"] == first["sighting_id"]


def test_unknown_probe_is_never_identified(operator, manifest, demo_dir):
    for rel in manifest["unknown_probes"]:
        r = operator.recognize(demo_dir / rel, location="Integration Unknown")
        if r.status_code == 422:  # no face / too small: safe outcome
            continue
        assert r.status_code == 200, r.text
        b = r.json()
        assert b["status"] in ("unknown", "needs_review"), f"{rel} identified as {b.get('person')}"
        # needs_review carries a provisional best candidate (never confirmed); unknown has none
        if b["status"] == "unknown":
            assert b["person"] is None
        assert b["display"] in ("Unknown", "Unknown / Needs review")


def test_review_queue_actions(operator, admin, manifest, demo_dir):
    # make sure at least one unknown sighting exists
    operator.recognize(demo_dir / manifest["unknown_probes"][0], location="Integration Review")
    q = operator.get("/review", params={"limit": 50}).json()
    if not q["items"]:
        pytest.skip("review queue empty (unknown faces may have been rejected as no-face)")
    item = q["items"][0]
    assert "candidates" in item
    r = operator.post(f"/review/{item['id']}/reject", json={"note": "integration test"})
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    again = operator.post(f"/review/{item['id']}/reject", json={})
    assert again.status_code == 409  # already reviewed
    audit = admin.get("/audit", params={"action": "review.reject", "limit": 5}).json()
    assert audit["total"] >= 1


def test_actions_are_audit_logged(admin):
    a = admin.get("/audit", params={"action": "recognize.mobile", "limit": 5}).json()
    assert a["total"] >= 1
    # audit entries must never carry biometric payloads
    blob = str(a["items"][:5]).lower()
    assert "embedding" not in blob


def test_stats_overview(viewer):
    ov = viewer.get("/stats/overview").json()
    assert ov["persons"]["total"] >= 2 and "engine" in ov
