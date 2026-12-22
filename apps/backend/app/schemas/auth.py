"""Pydantic schemas for auth, users and audit endpoints (owner: backend-auth)."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

RoleLiteral = Literal["admin", "operator", "viewer"]


def _norm_username(v: str) -> str:
    v = v.strip().lower()
    if not USERNAME_RE.match(v):
        raise ValueError("username must be 3-64 chars of a-z 0-9 . _ - and start alphanumeric")
    return v


def _check_email(v: str | None) -> str | None:
    if v is None or v == "":
        return None
    v = v.strip()
    if len(v) > 255 or not EMAIL_RE.match(v):
        raise ValueError("invalid email")
    return v


COMMON_PASSWORDS = {
    "password", "password1", "password12", "password123", "password1234", "password12345",
    "passw0rd123", "1234567890", "12345678910", "123456789012", "qwertyuiop", "qwerty12345",
    "qwerty123456", "letmein123", "welcome123", "admin12345", "administrator", "changeme123",
    "iloveyou123", "abc1234567", "1q2w3e4r5t", "college123", "campusface",
}  # fmt: skip


def check_password_strength(v: str) -> str:
    """Basic policy: 10+ chars, not a common password, not a single repeated character, and at
    least two character classes (letters / digits / symbols)."""
    low = v.lower()
    if low in COMMON_PASSWORDS or low.rstrip("0123456789!") in COMMON_PASSWORDS:
        raise ValueError("password is too common")
    if len(set(v)) < 4:
        raise ValueError("password is too repetitive")
    classes = sum(
        [any(c.isalpha() for c in v), any(c.isdigit() for c in v), any(not c.isalnum() for c in v)]
    )
    if classes < 2:
        raise ValueError("password must mix at least two of: letters, digits, symbols")
    return v


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    email: str | None = None
    full_name: str | None = None
    role: str
    is_active: bool
    must_change_password: bool = False
    last_login_at: datetime | None = None
    created_at: datetime | None = None


class LoginUser(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    role: str
    full_name: str | None = None
    must_change_password: bool = False


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: LoginUser


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=10, max_length=256)

    _p = field_validator("new_password")(check_password_strength)


class UserCreate(BaseModel):
    username: str
    password: str = Field(min_length=10, max_length=256)
    role: RoleLiteral
    must_change_password: bool = True  # demo/seed users may opt out; real users keep the default
    email: str | None = None
    full_name: str | None = Field(default=None, max_length=200)

    _u = field_validator("username")(_norm_username)
    _p = field_validator("password")(check_password_strength)
    _e = field_validator("email")(_check_email)


class UserUpdate(BaseModel):
    role: RoleLiteral | None = None
    is_active: bool | None = None
    full_name: str | None = Field(default=None, max_length=200)
    email: str | None = None
    password: str | None = Field(default=None, min_length=10, max_length=256)
    must_change_password: bool | None = None

    _e = field_validator("email")(_check_email)

    @field_validator("password")
    @classmethod
    def _pw(cls, v: str | None) -> str | None:
        return check_password_strength(v) if v is not None else v


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ts: datetime
    actor_id: uuid.UUID | None = None
    actor_username: str | None = None
    actor_role: str | None = None
    action: str
    target_type: str | None = None
    target_id: str | None = None
    details: dict[str, Any] | None = None
    ip: str | None = None
    request_id: str | None = None


class RetentionRunRequest(BaseModel):
    dry_run: bool = False


class RetentionReportOut(BaseModel):
    dry_run: bool
    snapshots_deleted: int
    raw_events_deleted: int
    sightings_deleted: int
    audit_deleted: int
    objects_deleted: int
    errors: int
