"""Shared pytest fixtures: SQLite in-memory DB, fakeredis, TestClient, user/token helpers.

Environment is set BEFORE any `app` import so Settings/limiter pick it up. Helper names other
test modules may rely on: settings, db, redis_client, client, make_user, auth_headers,
admin_user/operator_user/viewer_user, admin_headers/operator_headers/viewer_headers,
make_person, make_camera, service_headers.
"""

from __future__ import annotations

import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="cf-tests-")
os.environ.update(
    {
        "CF_ENV_FILE": "",
        "ENV": "development",
        "DATABASE_URL": "sqlite://",
        "STORAGE_BACKEND": "local",
        "LOCAL_STORAGE_DIR": os.path.join(_TMP, "storage"),
        "RATE_LIMIT_STORAGE_URI": "memory://",
        "JWT_SECRET": "test-jwt-secret-test-jwt-secret-0123456789",
        "SERVICE_TOKEN": "test-service-token",
        "ADMIN_BOOTSTRAP_PASSWORD": "test-admin-password",
    }
)

import uuid  # noqa: E402

import fakeredis  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import db as db_module  # noqa: E402
from app.core.config import Settings, get_settings  # noqa: E402
from app.core.deps import get_redis  # noqa: E402
from app.core.security import create_access_token, hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base, Camera, Person, User  # noqa: E402


@pytest.fixture
def settings() -> Settings:
    return get_settings()


@pytest.fixture
def engine():
    eng = db_module.make_engine("sqlite://")
    db_module.set_engine(eng)
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)
    db_module.set_engine(None)
    eng.dispose()


@pytest.fixture
def db(engine):
    session = db_module.get_sessionmaker()()
    yield session
    session.close()


@pytest.fixture
def redis_client():
    r = fakeredis.FakeRedis()
    yield r
    r.flushall()


@pytest.fixture
def client(engine, redis_client):
    app.dependency_overrides[get_redis] = lambda: redis_client
    # No `with`: lifespan (bootstrap admin, engine warm-up) is not run in unit tests.
    yield TestClient(app)
    app.dependency_overrides.clear()


def make_user(db, username: str, role: str = "viewer", password: str = "password-12345") -> User:
    user = User(
        username=username.lower(), password_hash=hash_password(password), role=role, is_active=True
    )
    db.add(user)
    db.commit()
    return user


def auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(user_id=str(user.id), username=user.username, role=user.role)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def admin_user(db):
    return make_user(db, "admin1", "admin")


@pytest.fixture
def operator_user(db):
    return make_user(db, "operator1", "operator")


@pytest.fixture
def viewer_user(db):
    return make_user(db, "viewer1", "viewer")


@pytest.fixture
def admin_headers(admin_user):
    return auth_headers(admin_user)


@pytest.fixture
def operator_headers(operator_user):
    return auth_headers(operator_user)


@pytest.fixture
def viewer_headers(viewer_user):
    return auth_headers(viewer_user)


@pytest.fixture
def service_headers(settings):
    return {"Authorization": f"Bearer {settings.service_token}"}


@pytest.fixture
def make_person(db):
    def _make(code: str | None = None, name: str = "Test Person", role: str = "student", **kw):
        from datetime import UTC, datetime

        kw.setdefault("consent_recorded_at", datetime.now(UTC))
        p = Person(person_code=code or f"S{uuid.uuid4().hex[:6]}", name=name, role=role, **kw)
        db.add(p)
        db.commit()
        return p

    return _make


@pytest.fixture
def make_camera(db):
    def _make(code: str | None = None, name: str = "Cam", location: str = "Main Gate", **kw):
        c = Camera(
            camera_code=code or f"CAM-{uuid.uuid4().hex[:6]}", name=name, location=location, **kw
        )
        db.add(c)
        db.commit()
        return c

    return _make
