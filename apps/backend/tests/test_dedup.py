from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import RecognitionEventRaw, Sighting
from app.recognition.base import BBox, Candidate
from app.services import dedup
from app.services.sightings import EngineResult, record_recognition

T0 = datetime(2026, 1, 5, 9, 0, 0, tzinfo=UTC)
NOW = T0 + timedelta(hours=1)  # "server now": all frame timestamps are in the past


def rec(db, redis, person, camera, conf, ts, *, track=None, settings=None, crop=b"x"):
    cands = [Candidate(person.person_code, conf, conf)] if person else []
    return record_recognition(
        db,
        engine_result=EngineResult("opencv_sface", cands),
        camera=camera,
        source="cctv_rtsp",
        track_id=track,
        frame_ts=ts,
        crop_bytes=crop,
        bbox=BBox(1, 2, 3, 4),
        redis=redis,
        settings=settings,
        now=NOW,
    )


def count(db):
    return len(db.execute(select(Sighting)).scalars().all())


def test_same_person_camera_within_window_merges(
    db, redis_client, make_person, make_camera, settings
):
    p, c = make_person(), make_camera()
    a = rec(db, redis_client, p, c, 0.85, T0)
    b = rec(db, redis_client, p, c, 0.95, T0 + timedelta(seconds=29))
    assert not a.deduplicated and b.deduplicated
    assert a.sighting.id == b.sighting.id and count(db) == 1
    s = db.get(Sighting, a.sighting.id)
    assert s.hit_count == 2
    assert s.last_seen_at == T0 + timedelta(seconds=29)
    assert s.seen_at == T0
    assert s.confidence == 0.95  # best kept
    # a raw event is written for BOTH attempts
    assert len(db.execute(select(RecognitionEventRaw)).scalars().all()) == 2


def test_lower_confidence_hit_keeps_best_snapshot_and_confidence(
    db, redis_client, make_person, make_camera
):
    p, c = make_person(), make_camera()
    a = rec(db, redis_client, p, c, 0.95, T0)
    key = a.sighting.snapshot_path
    rec(db, redis_client, p, c, 0.82, T0 + timedelta(seconds=5))
    s = db.get(Sighting, a.sighting.id)
    assert s.confidence == 0.95 and s.snapshot_path == key and s.hit_count == 2


def test_after_window_creates_new_sighting(db, redis_client, make_person, make_camera, settings):
    p, c = make_person(), make_camera()
    rec(db, redis_client, p, c, 0.9, T0)
    b = rec(db, redis_client, p, c, 0.9, T0 + timedelta(seconds=settings.dedup_window_seconds + 1))
    assert not b.deduplicated and count(db) == 2


def test_window_boundary_is_inclusive(db, redis_client, make_person, make_camera, settings):
    p, c = make_person(), make_camera()
    rec(db, redis_client, p, c, 0.9, T0)
    b = rec(db, redis_client, p, c, 0.9, T0 + timedelta(seconds=settings.dedup_window_seconds))
    assert b.deduplicated


def test_window_slides_with_last_seen(db, redis_client, make_person, make_camera):
    p, c = make_person(), make_camera()
    rec(db, redis_client, p, c, 0.9, T0)
    rec(db, redis_client, p, c, 0.9, T0 + timedelta(seconds=25))
    b = rec(db, redis_client, p, c, 0.9, T0 + timedelta(seconds=50))  # 25s after last hit
    assert b.deduplicated and count(db) == 1


def test_different_camera_or_person_does_not_merge(db, redis_client, make_person, make_camera):
    p1, p2 = make_person(), make_person()
    c1, c2 = make_camera(), make_camera()
    rec(db, redis_client, p1, c1, 0.9, T0)
    assert not rec(db, redis_client, p1, c2, 0.9, T0 + timedelta(seconds=1)).deduplicated
    assert not rec(db, redis_client, p2, c1, 0.9, T0 + timedelta(seconds=1)).deduplicated
    assert count(db) == 3


def test_db_fallback_when_redis_empty(db, redis_client, make_person, make_camera):
    p, c = make_person(), make_camera()
    rec(db, redis_client, p, c, 0.9, T0)
    redis_client.flushall()  # simulate lost keys
    assert rec(db, redis_client, p, c, 0.9, T0 + timedelta(seconds=3)).deduplicated


def test_works_without_redis(db, make_person, make_camera):
    p, c = make_person(), make_camera()
    rec(db, None, p, c, 0.9, T0)
    assert rec(db, None, p, c, 0.9, T0 + timedelta(seconds=3)).deduplicated


def test_redis_key_has_window_ttl(db, redis_client, make_person, make_camera, settings):
    p, c = make_person(), make_camera()
    r = rec(db, redis_client, p, c, 0.9, T0)
    key = dedup.person_key(p.id, c.id)
    assert redis_client.get(key).decode() == str(r.sighting.id)
    assert 0 < redis_client.ttl(key) <= settings.dedup_window_seconds


def test_unknown_dedups_by_track_only(db, redis_client, make_camera):
    c = make_camera()
    a = rec(db, redis_client, None, c, 0, T0, track="t:1")
    b = rec(db, redis_client, None, c, 0, T0 + timedelta(seconds=5), track="t:1")
    other = rec(db, redis_client, None, c, 0, T0 + timedelta(seconds=6), track="t:2")
    no_track = rec(db, redis_client, None, c, 0, T0 + timedelta(seconds=7), track=None)
    assert b.deduplicated and a.sighting.id == b.sighting.id
    assert not other.deduplicated and not no_track.deduplicated
    assert count(db) == 3


def test_human_reviewed_sighting_is_not_merged_into(db, redis_client, make_person, make_camera):
    p, c = make_person(), make_camera()
    a = rec(db, redis_client, p, c, 0.9, T0)
    s = db.get(Sighting, a.sighting.id)
    s.status = "confirmed"
    db.commit()
    b = rec(db, redis_client, p, c, 0.9, T0 + timedelta(seconds=2))
    assert not b.deduplicated and b.sighting.id != a.sighting.id


def test_status_upgrades_review_to_identified(db, redis_client, make_person, make_camera):
    p, c = make_person(), make_camera()
    a = rec(db, redis_client, p, c, 0.7, T0)  # needs_review
    assert a.sighting.status == "needs_review"
    b = rec(db, redis_client, p, c, 0.9, T0 + timedelta(seconds=2))
    assert b.deduplicated and db.get(Sighting, a.sighting.id).status == "identified"
    # and an identified sighting is never downgraded by a weaker later hit
    rec(db, redis_client, p, c, 0.7, T0 + timedelta(seconds=4))
    assert db.get(Sighting, a.sighting.id).status == "identified"


def test_future_frame_ts_is_clamped_to_now():
    assert dedup.clamp_ts(NOW + timedelta(days=1), NOW) == NOW
    assert dedup.clamp_ts(None, NOW) == NOW
    naive = datetime(2026, 1, 5, 9, 0, 0)
    assert dedup.clamp_ts(naive, NOW).tzinfo is not None


def test_mobile_location_only_dedups_per_location(db, redis_client, make_person):
    p = make_person()

    def hit(loc, ts):
        return record_recognition(
            db,
            engine_result=EngineResult("opencv_sface", [Candidate(p.person_code, 0.9, 0.9)]),
            camera=None,
            source="mobile_camera",
            track_id=None,
            frame_ts=ts,
            crop_bytes=None,
            bbox=None,
            location=loc,
            redis=redis_client,
            now=NOW,
        )

    assert not hit("Library", T0).deduplicated
    assert hit("Library", T0 + timedelta(seconds=5)).deduplicated
    assert not hit("Canteen", T0 + timedelta(seconds=6)).deduplicated


def test_unknown_track_later_identified_upgrades_in_place(
    db, redis_client, make_person, make_camera
):
    p, c = make_person(), make_camera()
    a = rec(db, redis_client, None, c, 0, T0, track="t:9")
    assert a.sighting.status == "unknown"
    b = rec(db, redis_client, p, c, 0.9, T0 + timedelta(seconds=3), track="t:9")
    assert b.deduplicated and b.sighting.id == a.sighting.id
    s = db.get(Sighting, a.sighting.id)
    assert s.person_id == p.id and s.status == "identified"
    assert s.hit_count == 2 and abs(s.confidence - 0.9) < 1e-6
    assert count(db) == 1


def test_unknown_track_upgrade_requires_same_camera(db, redis_client, make_person, make_camera):
    p, c1, c2 = make_person(), make_camera(), make_camera()
    rec(db, redis_client, None, c1, 0, T0, track="t:9")
    b = rec(db, redis_client, p, c2, 0.9, T0 + timedelta(seconds=3), track="t:9")
    assert not b.deduplicated and count(db) == 2


def test_redis_hit_never_overwrites_reviewed_sighting(db, redis_client, make_person, make_camera):
    p, c = make_person(), make_camera()
    a = rec(db, redis_client, p, c, 0.9, T0)
    s = db.get(Sighting, a.sighting.id)
    s.status = "confirmed"
    db.commit()
    b = rec(db, redis_client, p, c, 0.9, T0 + timedelta(seconds=2))
    assert not b.deduplicated
    assert db.get(Sighting, a.sighting.id).status == "confirmed"
