"""Retention deletes only old rows (+ their stored objects) and honours 0 = keep forever."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.core.config import Settings
from app.models import AuditLog, RecognitionEventRaw, Sighting
from app.models.types import utcnow
from app.services.retention import run_retention


class FakeStorage:
    def __init__(self, fail: bool = False):
        self.deleted: list[str] = []
        self.fail = fail

    def delete(self, key: str) -> None:
        if self.fail:
            raise OSError("boom")
        self.deleted.append(key)


def cfg(**kw) -> Settings:
    base = dict(
        retention_snapshots_days=30,
        retention_raw_events_days=14,
        retention_audit_days=365,
        retention_sightings_days=180,
    )
    return Settings(_env_file=None, **{**base, **kw})


def sighting(db, age_days: int, key: str | None) -> Sighting:
    t = utcnow() - timedelta(days=age_days)
    s = Sighting(
        status="unknown",
        source="mobile_camera",
        engine="x",
        seen_at=t,
        last_seen_at=t,
        snapshot_path=key,
    )
    db.add(s)
    db.flush()
    return s


@pytest.fixture
def seeded(db):
    old_s = sighting(db, 60, "snapshots/2026/01/01/old.jpg")
    new_s = sighting(db, 1, "snapshots/2026/02/01/new.jpg")
    ancient = sighting(db, 400, "snapshots/2025/01/01/ancient.jpg")
    now = utcnow()
    db.add_all(
        [
            RecognitionEventRaw(
                received_at=now - timedelta(days=20), image_key="raw/old.jpg", sighting_id=old_s.id
            ),
            RecognitionEventRaw(received_at=now - timedelta(days=2), sighting_id=new_s.id),
            AuditLog(action="old", ts=now - timedelta(days=400)),
            AuditLog(action="new", ts=now - timedelta(days=10)),
        ]
    )
    db.commit()
    return old_s, new_s, ancient


def test_deletes_only_old_rows_and_objects(db, seeded):
    old_s, new_s, ancient = seeded
    st = FakeStorage()
    rep = run_retention(db, settings=cfg(), storage=st)
    db.expire_all()
    # snapshot: old (60d) + ancient (400d) objects gone, row of 60d kept w/o path, ancient row purged
    assert rep.sightings_deleted == 1 and db.get(Sighting, ancient.id) is None
    assert db.get(Sighting, old_s.id).snapshot_path is None
    assert db.get(Sighting, new_s.id).snapshot_path == "snapshots/2026/02/01/new.jpg"
    assert (
        "snapshots/2026/01/01/old.jpg" in st.deleted
        and "snapshots/2025/01/01/ancient.jpg" in st.deleted
    )
    assert "frames/2026/01/01/old.jpg" in st.deleted
    assert "snapshots/2026/02/01/new.jpg" not in st.deleted
    assert rep.snapshots_deleted == 2  # old + ancient handled by the snapshot pass
    assert rep.raw_events_deleted == 1 and "raw/old.jpg" in st.deleted
    assert db.query(RecognitionEventRaw).count() == 1
    assert rep.audit_deleted == 1
    assert [a.action for a in db.query(AuditLog).all()] == ["new"]


def test_dry_run_changes_nothing(db, seeded):
    st = FakeStorage()
    rep = run_retention(db, settings=cfg(), storage=st, dry_run=True)
    assert rep.dry_run and rep.snapshots_deleted == 2 and rep.audit_deleted == 1
    assert st.deleted == [] and db.query(Sighting).count() == 3
    assert db.query(AuditLog).count() == 2


def test_zero_means_keep_forever(db, seeded):
    st = FakeStorage()
    rep = run_retention(
        db,
        settings=cfg(
            retention_snapshots_days=0,
            retention_raw_events_days=0,
            retention_audit_days=0,
            retention_sightings_days=0,
        ),
        storage=st,
    )
    assert rep.as_dict() == dict.fromkeys(rep.as_dict(), 0)
    assert db.query(Sighting).count() == 3 and st.deleted == []


def test_storage_failure_keeps_rows_for_retry(db, seeded):
    rep = run_retention(db, settings=cfg(), storage=FakeStorage(fail=True))
    assert rep.errors > 0 and rep.snapshots_deleted == 0 and rep.sightings_deleted == 0
    assert db.query(Sighting).filter(Sighting.snapshot_path.is_not(None)).count() == 3
    # next run with healthy storage catches up
    rep2 = run_retention(db, settings=cfg(), storage=FakeStorage())
    assert rep2.errors == 0 and rep2.snapshots_deleted == 2


def test_manual_run_endpoint_admin_only_and_audited(
    client, db, seeded, admin_headers, operator_headers, monkeypatch
):
    from app.services import retention

    monkeypatch.setattr(retention, "get_settings", lambda: cfg())
    import sys
    import types

    fake = types.ModuleType("app.services.storage")
    fake.get_storage = lambda s: FakeStorage()
    monkeypatch.setitem(sys.modules, "app.services.storage", fake)
    assert client.post("/api/v1/retention/run", headers=operator_headers).status_code == 403
    r = client.post("/api/v1/retention/run", json={"dry_run": True}, headers=admin_headers)
    assert r.status_code == 200 and r.json()["dry_run"] is True and r.json()["audit_deleted"] == 1
    assert db.query(AuditLog).filter_by(action="retention.run").count() == 1
