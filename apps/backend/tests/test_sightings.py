from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import RecognitionEventRaw, Sighting
from app.recognition.base import BBox, Candidate
from app.services.sightings import EngineResult, record_recognition
from app.services.storage import get_storage

T0 = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
NOW = T0 + timedelta(hours=1)


def rec(db, redis, cands, camera, **kw):
    return record_recognition(
        db,
        engine_result=EngineResult("opencv_sface", cands, latency_ms=12.5, faces_detected=2),
        camera=camera,
        source=kw.pop("source", "cctv_rtsp"),
        track_id=kw.pop("track_id", "cam:1"),
        frame_ts=kw.pop("frame_ts", T0),
        crop_bytes=kw.pop("crop_bytes", b"\xff\xd8crop"),
        bbox=kw.pop("bbox", BBox(10, 20, 100, 110)),
        redis=redis,
        now=NOW,
        **kw,
    )


def test_identified_sighting_persisted_with_snapshot_and_raw_event(
    db, redis_client, make_person, make_camera
):
    p = make_person(name="Asha Rao")
    cam = make_camera(location="Library")
    r = rec(
        db,
        redis_client,
        [Candidate(p.person_code, 0.91, 0.5)],
        cam,
        quality={"blur": 120.0},
        frame_size=(1280, 720),
    )
    s = db.get(Sighting, r.sighting.id)
    assert (s.status, s.person_id, s.camera_id) == ("identified", p.id, cam.id)
    assert s.location_text == "Library" and s.source == "cctv_rtsp" and s.engine == "opencv_sface"
    assert s.confidence == 0.91 and s.native_score == 0.5 and s.seen_at == T0
    assert s.bbox_json["x"] == 10 and s.bbox_json["frame_w"] == 1280
    assert s.bbox_json["top_candidates"][0]["person_id"] == str(p.id)
    assert s.snapshot_path.startswith("snapshots/2026/01/05/")
    assert get_storage().get(s.snapshot_path) == b"\xff\xd8crop"
    ev = db.execute(select(RecognitionEventRaw)).scalar_one()
    assert ev.sighting_id == s.id and ev.payload["decision"] == "identified"
    assert ev.payload["native_score"] == 0.5 and ev.payload["thresholds"]["match"] == 0.8
    assert ev.payload["latency_ms"] == 12.5
    assert "embedding" not in str(ev.payload)


def test_low_confidence_needs_review_keeps_provisional_person(
    db, redis_client, make_person, make_camera
):
    p = make_person()
    r = rec(db, redis_client, [Candidate(p.person_code, 0.7, 0.3)], make_camera())
    assert r.sighting.status == "needs_review" and r.sighting.person_id == p.id
    assert r.decision.status == "needs_review"


def test_below_unknown_threshold_is_unknown_without_person(
    db, redis_client, make_person, make_camera
):
    p = make_person()
    r = rec(db, redis_client, [Candidate(p.person_code, 0.4, 0.2)], make_camera())
    s = r.sighting
    assert s.status == "unknown" and s.person_id is None and s.confidence == 0.4
    assert s.bbox_json["top_candidates"][0]["person_id"] == str(p.id)  # audit only
    assert r.person is None


def test_no_candidates_unknown(db, redis_client, make_camera):
    r = rec(db, redis_client, [], make_camera())
    assert r.sighting.status == "unknown" and r.sighting.confidence == 0.0


def test_inactive_person_is_never_matched(db, redis_client, make_person, make_camera):
    inactive = make_person(status="inactive")
    active = make_person()
    r = rec(
        db,
        redis_client,
        [Candidate(inactive.person_code, 0.95, 0.9), Candidate(active.person_code, 0.7, 0.3)],
        make_camera(),
    )
    # inactive top candidate dropped, re-evaluated on the remaining one
    assert r.sighting.person_id == active.id and r.sighting.status == "needs_review"


def test_unknown_subject_code_is_dropped(db, redis_client, make_camera):
    r = rec(db, redis_client, [Candidate("GHOST-1", 0.99, 0.9)], make_camera())
    assert r.sighting.status == "unknown"


def test_per_engine_thresholds_apply(db, redis_client, make_person, make_camera, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("MATCH_THRESHOLD_SFACE", "0.9")
    get_settings.cache_clear()
    try:
        p = make_person()
        r = rec(db, redis_client, [Candidate(p.person_code, 0.85, 0.4)], make_camera())
        assert r.sighting.status == "needs_review"
    finally:
        monkeypatch.delenv("MATCH_THRESHOLD_SFACE")
        get_settings.cache_clear()


def test_storage_failure_does_not_lose_sighting(
    db, redis_client, make_person, make_camera, monkeypatch
):
    import app.services.sightings as mod

    class Broken:
        def put(self, *a, **k):
            raise OSError("disk full")

    monkeypatch.setattr(mod, "get_storage", lambda s=None: Broken())
    p = make_person()
    r = rec(db, redis_client, [Candidate(p.person_code, 0.9, 0.5)], make_camera())
    assert r.sighting.snapshot_path is None
    assert db.execute(select(Sighting)).scalar_one().person_id == p.id


def test_low_confidence_lookalike_is_not_merged_into_identified_sighting(
    db, redis_client, make_person, make_camera
):
    p = make_person()
    cam = make_camera()
    a = rec(db, redis_client, [Candidate(p.person_code, 0.93, 0.7)], cam, track_id="cam:1")
    b = rec(
        db,
        redis_client,
        [Candidate(p.person_code, 0.70, 0.3)],
        cam,
        track_id="cam:2",
        frame_ts=T0 + timedelta(seconds=5),
    )
    assert not b.deduplicated and b.sighting.id != a.sighting.id
    assert b.sighting.status == "needs_review"
    assert db.get(Sighting, a.sighting.id).status == "identified"
