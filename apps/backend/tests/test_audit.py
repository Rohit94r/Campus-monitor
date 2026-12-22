"""Audit service + API."""

from __future__ import annotations

from datetime import timedelta

from app.core.deps import Principal
from app.models import AuditLog
from app.models.types import utcnow
from app.services.audit import log_action, sanitize_details


def test_log_action_records_actor_and_redacts(db, admin_user):
    actor = Principal(id=admin_user.id, username="admin1", role="admin")
    log_action(
        db,
        actor=actor,
        action="person.create",
        target_type="person",
        target_id="abc",
        details={
            "name": "A",
            "password": "hunter2",
            "nested": {"api_token": "t", "ok": 1},
            "embedding": [0.1] * 128,
            "blob": b"\xff" * 10,
            "long": "x" * 900,
        },
    )
    db.commit()
    row = db.query(AuditLog).one()
    assert row.actor_id == admin_user.id and row.actor_username == "admin1"
    assert row.details["password"] == "[redacted]"
    assert row.details["nested"] == {"api_token": "[redacted]", "ok": 1}
    assert row.details["embedding"] == "[redacted]"
    assert "bytes omitted" in row.details["blob"]
    assert len(row.details["long"]) < 600


def test_system_actor_and_empty_details(db):
    log_action(db, actor=None, action="retention.run")
    db.commit()
    row = db.query(AuditLog).one()
    assert row.actor_username == "system" and row.details is None
    assert sanitize_details(None) is None


def test_audit_api_filters_and_admin_only(client, db, admin_headers, operator_headers, admin_user):
    now = utcnow()
    db.add_all(
        [
            AuditLog(
                action="person.create",
                actor_username="op",
                target_type="person",
                target_id="1",
                ts=now - timedelta(days=3),
            ),
            AuditLog(
                action="review.confirm",
                actor_username="op",
                target_type="sighting",
                target_id="2",
                ts=now - timedelta(days=1),
            ),
            AuditLog(
                action="person.delete",
                actor_username="admin1",
                target_type="person",
                target_id="3",
                ts=now,
            ),
        ]
    )
    db.commit()
    assert client.get("/api/v1/audit", headers=operator_headers).status_code == 403
    r = client.get("/api/v1/audit", params={"actor": "op"}, headers=admin_headers)
    assert r.status_code == 200 and r.json()["total"] == 2
    items = r.json()["items"]
    assert items[0]["action"] == "review.confirm"  # newest first
    assert "user_agent" not in items[0]
    r = client.get("/api/v1/audit", params={"action": "person.*"}, headers=admin_headers)
    assert r.json()["total"] == 2
    r = client.get("/api/v1/audit", params={"target_type": "sighting"}, headers=admin_headers)
    assert r.json()["total"] == 1
    frm = (now - timedelta(days=2)).isoformat()
    r = client.get("/api/v1/audit", params={"from": frm, "actor": "op"}, headers=admin_headers)
    assert r.json()["total"] == 1
    # reading the audit log is itself audited
    assert db.query(AuditLog).filter_by(action="audit.view").count() >= 1
    r = client.get("/api/v1/audit", params={"limit": 1}, headers=admin_headers)
    assert len(r.json()["items"]) == 1 and r.json()["limit"] == 1
