"""`python -m app.cli <command>`: create-user | reset-password | run-retention | erase-person."""

from __future__ import annotations

import argparse
import json
import uuid

from app.cli.create_admin import read_password, upsert_user
from app.core.config import get_settings
from app.core.logging import configure_logging


def _cmd_create_user(a) -> int:
    name, created = upsert_user(
        a.username,
        read_password(a.password),
        a.role,
        must_change=a.must_change,
        full_name=a.full_name,
    )
    print(f"{'created' if created else 'updated'} user {name} ({a.role})")
    return 0


def _cmd_reset_password(a) -> int:
    from app.core.db import session_scope
    from app.core.deps import Principal
    from app.core.security import hash_password
    from app.models.user import User
    from app.services.audit import log_action

    pw = read_password(a.password)
    if len(pw) < 10:
        raise SystemExit("password must be at least 10 characters")
    with session_scope() as db:
        user = db.query(User).filter(User.username == a.username.strip().lower()).one_or_none()
        if user is None:
            raise SystemExit(f"user {a.username!r} not found")
        user.password_hash = hash_password(pw)
        user.must_change_password = True
        user.failed_logins = 0
        user.locked_until = None
        log_action(
            db,
            actor=Principal(None, "cli", "admin"),
            action="user.update",
            target_type="user",
            target_id=str(user.id),
            details={"username": user.username, "changed": {"password_reset": True}},
        )
    print(f"password reset for {a.username}")
    return 0


def _cmd_run_retention(a) -> int:
    from app.jobs.retention import run_retention_job

    print(json.dumps(run_retention_job(dry_run=a.dry_run)))
    return 0


def _cmd_erase_person(a) -> int:
    """Right-to-erasure: delegates to app.services.persons.erase_person (owned by backend-people)."""
    from app.core.db import session_scope
    from app.core.deps import Principal
    from app.models.person import Person

    try:
        from app.services.persons import erase_person
    except ImportError as exc:  # pragma: no cover
        raise SystemExit(f"erase_person service not available: {exc}") from exc
    with session_scope() as db:
        try:
            pid = uuid.UUID(a.person)
            person = db.get(Person, pid)
        except ValueError:
            person = db.query(Person).filter(Person.person_code == a.person).one_or_none()
        if person is None:
            raise SystemExit(f"person {a.person!r} not found")
        if not a.yes:
            raise SystemExit(f"refusing to erase {person.person_code} without --yes (irreversible)")
        erase_person(db, person.id, Principal(None, "cli", "admin"))
    print(f"erased {a.person}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("create-user", help="create or update a user")
    c.add_argument("username")
    c.add_argument("--password")
    c.add_argument("--role", default="operator", choices=["admin", "operator", "viewer"])
    c.add_argument("--full-name")
    c.add_argument("--must-change", action="store_true")
    c.set_defaults(fn=_cmd_create_user)

    r = sub.add_parser("reset-password", help="reset a user's password")
    r.add_argument("username")
    r.add_argument("--password")
    r.set_defaults(fn=_cmd_reset_password)

    t = sub.add_parser("run-retention", help="apply the retention policy now")
    t.add_argument("--dry-run", action="store_true")
    t.set_defaults(fn=_cmd_run_retention)

    e = sub.add_parser("erase-person", help="irreversibly erase a person (uuid or person_code)")
    e.add_argument("person")
    e.add_argument("--yes", action="store_true")
    e.set_defaults(fn=_cmd_erase_person)

    a = p.parse_args(argv)
    configure_logging(get_settings().log_level, "cli")
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
