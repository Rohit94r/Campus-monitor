"""Live-stack integration fixtures. Skipped unless INTEGRATION_BASE_URL is set.

    INTEGRATION_BASE_URL=http://localhost:8080 pytest tests/integration -m integration

Prereqs: stack running, `python scripts/demo/prepare_data.py` done (data/demo). Users are the demo
users from scripts/seed.py (created here if missing, using the bootstrap admin from .env or
INTEGRATION_ADMIN_USERNAME / INTEGRATION_ADMIN_PASSWORD).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx
import pytest

REPO = Path(__file__).resolve().parents[4]
DEMO = REPO / "data" / "demo"
BASE = os.getenv("INTEGRATION_BASE_URL", "").rstrip("/")

sys.path.insert(0, str(REPO / "scripts"))


def pytest_collection_modifyitems(config, items):
    if BASE:
        return
    skip = pytest.mark.skip(reason="INTEGRATION_BASE_URL not set (live stack required)")
    here = str(Path(__file__).parent)
    for item in items:
        if str(item.fspath).startswith(here):
            item.add_marker(skip)


class Client:
    def __init__(self, token: str | None = None):
        self.http = httpx.Client(timeout=120)
        self.token = token

    def req(self, method: str, path: str, **kw) -> httpx.Response:
        headers = kw.pop("headers", {})
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        import time

        for _attempt in range(6):  # back off on 429 (per-user rate limits); files must be bytes
            r = self.http.request(method, f"{BASE}/api/v1{path}", headers=headers, **kw)
            if r.status_code != 429:
                return r
            time.sleep(min(float(r.headers.get("retry-after", 5) or 5), 20))
        return r

    def get(self, path: str, **kw) -> httpx.Response:
        return self.req("GET", path, **kw)

    def post(self, path: str, **kw) -> httpx.Response:
        return self.req("POST", path, **kw)

    def recognize(self, image: Path, location: str = "Integration Test") -> httpx.Response:
        return self.post(
            "/recognize",
            files={"image": (image.name, image.read_bytes(), "image/jpeg")},
            data={"location": location, "source": "mobile_camera"},
        )


@pytest.fixture(scope="session")
def manifest() -> dict:
    p = DEMO / "manifest.json"
    if not p.exists():
        pytest.skip("data/demo missing: run scripts/demo/prepare_data.py")
    return json.loads(p.read_text())


@pytest.fixture(scope="session")
def demo_dir() -> Path:
    return DEMO


@pytest.fixture(scope="session")
def tokens() -> dict[str, str]:
    import seed  # scripts/seed.py

    api = seed.Api(BASE)
    user = os.getenv("INTEGRATION_ADMIN_USERNAME") or seed.admin_credentials()[0]
    pwd = os.getenv("INTEGRATION_ADMIN_PASSWORD") or seed.admin_credentials()[1]
    try:
        api.login(user, pwd)
    except seed.ApiError:
        api.login("demo_admin", seed.demo_password())
    seed.seed_users(api)
    out = {"admin": api.token}
    for role in ("operator", "viewer"):
        a = seed.Api(BASE)
        a.login(f"demo_{role}", seed.demo_password())
        out[role] = a.token
    return out


@pytest.fixture(scope="session")
def admin(tokens) -> Client:
    return Client(tokens["admin"])


@pytest.fixture(scope="session")
def operator(tokens) -> Client:
    return Client(tokens["operator"])


@pytest.fixture(scope="session")
def viewer(tokens) -> Client:
    return Client(tokens["viewer"])


@pytest.fixture(scope="session")
def anon() -> Client:
    return Client()


@pytest.fixture(scope="session")
def enrolled(admin, manifest, demo_dir) -> dict[str, dict]:
    """Ensure the demo persons are enrolled (idempotent); returns {person_code: person}."""
    out: dict[str, dict] = {}
    for p in manifest["persons"][:2]:
        r = admin.get("/persons", params={"q": p["person_code"]})
        found = [x for x in r.json()["items"] if x["person_code"] == p["person_code"]]
        if found:
            person = found[0]
        else:
            r = admin.post(
                "/persons",
                json={
                    "person_code": p["person_code"],
                    "name": p["name"],
                    "role": p["role"],
                    "consent_reference": "DEMO-TEST-ONLY",
                },
            )
            assert r.status_code == 201, r.text
            person = r.json()
        if person.get("image_count", 0) < 3:
            files = [
                ("files", (f.name, f.read_bytes(), "image/jpeg"))
                for f in sorted((demo_dir / p["folder"]).glob("*.jpg"))
            ]
            r = admin.post(f"/persons/{person['id']}/images", files=files)
            assert r.status_code == 200, r.text
            person = admin.get(f"/persons/{person['id']}").json()
        out[p["person_code"]] = person
    return out
