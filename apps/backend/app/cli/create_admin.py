"""Create (or promote) an admin user: `python -m app.cli.create_admin --username admin`.

Password comes from --password, env CF_ADMIN_PASSWORD, or an interactive prompt (preferred:
nothing ends up in shell history).
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from app.core.db import session_scope
from app.core.deps import Principal
from app.core.security import hash_password
from app.models.user import User
from app.schemas.auth import USERNAME_RE
from app.services.audit import log_action


def upsert_user(
    username: str,
    password: str,
    role: str = "admin",
    *,
    must_change: bool = False,
    full_name: str | None = None,
) -> tuple[str, bool]:
    """Create the user, or reset password/role if it exists. Returns (username, created)."""
    username = username.strip().lower()
    if not USERNAME_RE.match(username):
        raise ValueError("invalid username (3-64 chars of a-z 0-9 . _ -)")
    if len(password) < 10:
        raise ValueError("password must be at least 10 characters")
    cli = Principal(id=None, username="cli", role="admin")
    with session_scope() as db:
        user = db.query(User).filter(User.username == username).one_or_none()
        created = user is None
        if created:
            user = User(username=username, role=role, full_name=full_name, password_hash="")
            db.add(user)
        user.password_hash = hash_password(password)
        user.role = role
        user.is_active = True
        user.must_change_password = must_change
        user.failed_logins = 0
        user.locked_until = None
        db.flush()
        log_action(
            db,
            actor=cli,
            action="user.create" if created else "user.update",
            target_type="user",
            target_id=str(user.id),
            details={"username": username, "role": role, "via": "cli"},
        )
    return username, created


def read_password(arg: str | None, confirm: bool = True) -> str:
    pw = arg or os.environ.get("CF_ADMIN_PASSWORD")
    if pw:
        return pw
    if not sys.stdin.isatty():
        raise SystemExit("no password: use --password, CF_ADMIN_PASSWORD or a TTY")
    pw = getpass.getpass("Password: ")
    if confirm and pw != getpass.getpass("Repeat: "):
        raise SystemExit("passwords do not match")
    return pw


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Create or reset an admin user")
    p.add_argument("--username", default="admin")
    p.add_argument("--password")
    p.add_argument("--role", default="admin", choices=["admin", "operator", "viewer"])
    p.add_argument("--full-name")
    a = p.parse_args(argv)
    name, created = upsert_user(
        a.username, read_password(a.password), a.role, full_name=a.full_name
    )
    print(f"{'created' if created else 'updated'} user {name} ({a.role})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
