#!/usr/bin/env python3
"""Seed demo users and cameras through the REST API (idempotent).

Creates (demo only; refuses to run unless ALLOW_DEMO_SEED=true or --yes):
  users    demo_admin / demo_operator / demo_viewer  (password: DEMO_PASSWORD, default below)
  cameras  cam1 'Main Gate' and cam2 'Library'  (kind=cctv, mock video files or RTSP mock)
           mobile-gate / mobile-library          (kind=mobile locations for the mobile app / PWA)

Enrollment of people is NOT done here; see scripts/demo/run_demo.sh (bulk_enroll.py).

Env / flags:
  BASE_URL (default http://localhost:8080)    the Caddy gateway or backend root
  CF_ADMIN_USERNAME / CF_ADMIN_PASSWORD       bootstrap admin (falls back to ADMIN_BOOTSTRAP_* in ./.env)
  DEMO_PASSWORD                               password for demo users (default DemoPass!2345)
  DEMO_CAMERA_MODE=file|rtsp                  file:///data/mock-videos/<cam>.mp4 (default) or
                                              rtsp://mediamtx:8554/<cam> (compose profile `dev`)
WARNING: demo credentials are well known. Never seed a production deployment.

Usage: apps/backend/.venv/bin/python scripts/seed.py [--yes]
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEMO_PASSWORD = "DemoPass!2345"
USERS = [
    ("demo_admin", "admin", "Demo Admin"),
    ("demo_operator", "operator", "Demo Operator"),
    ("demo_viewer", "viewer", "Demo Viewer"),
]
CAMERAS = [
    # code, name, location, kind, mock stream basename
    ("cam1", "Main Gate", "Main Gate", "cctv", "cam1"),
    ("cam2", "Library", "Library", "cctv", "cam2"),
    ("mobile-gate", "Mobile - Main Gate", "Main Gate", "mobile", None),
    ("mobile-library", "Mobile - Library", "Library", "mobile", None),
]


class ApiError(RuntimeError):
    pass


class Api:
    """Tiny bearer-token client around httpx."""

    def __init__(self, base_url: str, token: str | None = None, timeout: float = 120.0):
        self.base = base_url.rstrip("/")
        self.token = token
        self.http = httpx.Client(timeout=timeout)

    def _h(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def request(
        self,
        method: str,
        path: str,
        *,
        ok: tuple[int, ...] = (200, 201, 204),
        **kw: Any,
    ):
        r = self.send(method, f"{self.base}/api/v1{path}", headers=self._h(), **kw)
        if r.status_code not in ok:
            raise ApiError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        return r

    def send(self, method: str, url: str, *, max_wait: float = 90.0, **kw: Any):
        """httpx request that backs off on HTTP 429 (per-user/IP rate limits), honouring
        Retry-After, for up to `max_wait` seconds. File uploads are re-opened by the caller via
        `files` being bytes tuples; for streams pass `files_factory` instead."""
        factory = kw.pop("files_factory", None)
        waited = 0.0
        while True:
            if factory:
                kw["files"] = factory()
            r = self.http.request(method, url, **kw)
            if r.status_code != 429 or waited >= max_wait:
                return r
            try:
                delay = float(r.headers.get("retry-after", "") or 5)
            except ValueError:
                delay = 5.0
            delay = min(max(delay, 1.0), 20.0)
            print(f"   (rate limited, waiting {delay:.0f}s)", flush=True)
            time.sleep(delay)
            waited += delay

    def get(self, path: str, **kw: Any) -> Any:
        return self.request("GET", path, **kw).json()

    def login(self, username: str, password: str) -> dict[str, Any]:
        r = self.send(
            "POST",
            f"{self.base}/api/v1/auth/login",
            json={"username": username, "password": password},
        )
        if r.status_code != 200:
            raise ApiError(f"login {username} failed: {r.status_code} {r.text[:200]}")
        data = r.json()
        self.token = data["access_token"]
        return data


def read_dotenv(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.split(" #", 1)[0].strip().strip("'\"")
        out[k.strip()] = v
    return out


def admin_credentials() -> tuple[str, str]:
    env = read_dotenv(ROOT / ".env")
    user = os.getenv("CF_ADMIN_USERNAME") or env.get(
        "ADMIN_BOOTSTRAP_USERNAME", "admin"
    )
    pwd = os.getenv("CF_ADMIN_PASSWORD") or env.get("ADMIN_BOOTSTRAP_PASSWORD", "")
    return user, pwd


def demo_password() -> str:
    return os.getenv("DEMO_PASSWORD", DEFAULT_DEMO_PASSWORD)


def camera_url(basename: str, mode: str) -> str:
    if mode == "rtsp":
        return f"rtsp://mediamtx:8554/{basename}"
    return f"file:///data/mock-videos/{basename}.mp4"


def seed_users(api: Api) -> list[str]:
    existing = {
        u["username"]: u for u in api.get("/users", params={"limit": 200})["items"]
    }
    done = []
    for username, role, full in USERS:
        if username in existing:
            done.append(f"{username} (exists)")
            continue
        api.request(
            "POST",
            "/users",
            json={
                "username": username,
                "password": demo_password(),
                "role": role,
                "full_name": full,
                "must_change_password": False,  # demo users only; real users must change it
            },
        )
        done.append(f"{username} (created, {role})")
    return done


def seed_cameras(api: Api, mode: str) -> dict[str, dict[str, Any]]:
    """Create or re-activate demo cameras; returns {camera_code: camera}."""
    existing = {c["camera_code"]: c for c in api.get("/cameras")}
    result: dict[str, dict[str, Any]] = {}
    for code, name, location, kind, stream in CAMERAS:
        want_url = camera_url(stream, mode) if stream else None
        if code in existing:
            cam = existing[code]
            patch: dict[str, Any] = {}
            if not cam.get("active"):
                patch["active"] = True
            if patch:
                cam = api.request("PATCH", f"/cameras/{cam['id']}", json=patch).json()
            result[code] = cam
            continue
        body: dict[str, Any] = {
            "camera_code": code, "name": name, "location": location, "kind": kind, "active": True,
        }  # fmt: skip
        if want_url:
            body["rtsp_url"] = want_url
        result[code] = api.request("POST", "/cameras", json=body).json()
    return result


def run(
    base_url: str, mode: str | None = None
) -> tuple[Api, dict[str, dict[str, Any]]]:
    mode = mode or os.getenv("DEMO_CAMERA_MODE", "file")
    user, pwd = admin_credentials()
    api = Api(base_url)
    # prefer the seeded demo admin if the bootstrap admin password is unknown/changed
    try:
        data = api.login(user, pwd)
        if data["user"].get("must_change_password"):
            try:  # a seeded demo admin from an earlier run avoids touching the bootstrap admin
                api.login("demo_admin", demo_password())
                data = None
            except ApiError:
                api.login(user, pwd)
        if data is not None and data["user"].get("must_change_password"):
            # The bootstrap admin is blocked by the API until it changes its password. For the
            # DEMO we set it to DEMO_PASSWORD (documented in README); production never runs seed.
            api.request(
                "POST",
                "/auth/change-password",
                json={"current_password": pwd, "new_password": demo_password()},
            )
            print(f"[seed] bootstrap admin '{user}' password changed to DEMO_PASSWORD (demo only)")
            api.login(user, demo_password())
    except ApiError:
        api.login("demo_admin", demo_password())
    users = seed_users(api)
    cams = seed_cameras(api, mode)
    print("[seed] users:", ", ".join(users))
    for code, c in cams.items():
        print(
            f"[seed] camera {code}: {c['name']} @ {c['location']} kind={c.get('kind')} active={c.get('active')}"
        )
    return api, cams


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    ap.add_argument(
        "--base-url", default=os.getenv("BASE_URL", "http://localhost:8080")
    )
    ap.add_argument("--camera-mode", choices=["file", "rtsp"], default=None)
    ap.add_argument("--yes", action="store_true", help="same as ALLOW_DEMO_SEED=true")
    args = ap.parse_args()
    if not (args.yes or os.getenv("ALLOW_DEMO_SEED", "").lower() == "true"):
        print(
            "Refusing to seed: set ALLOW_DEMO_SEED=true or pass --yes (demo credentials are public)."
        )
        return 2
    try:
        run(args.base_url, args.camera_mode)
    except (ApiError, httpx.HTTPError) as exc:
        print(f"[seed] FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
