# ruff: noqa: F811
"""scripts/bulk_enroll.py: scanning, dry-run, in-process and HTTP modes."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.models import Person, PersonImage
from tests.test_persons_support import fake_engine, fake_store, make_image  # noqa: F401

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "bulk_enroll.py"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("bulk_enroll", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def tree(tmp_path):
    for role, folder, n, base in (
        ("students", "S1_Asha_Patel", 2, 5000),
        ("teachers", "T1_Dr_Rao", 1, 5100),
    ):
        d = tmp_path / role / folder
        d.mkdir(parents=True)
        for i in range(n):
            (d / f"{i}.jpg").write_bytes(make_image(base + i))
    return tmp_path


def test_dry_run(script, tree, capsys):
    assert script.main(["--root", str(tree), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "DRY RUN: 2 person folder(s)" in out and "S1" in out and "T1" in out


def test_in_process_idempotent(script, tree, db, fake_engine, fake_store, capsys):
    assert script.main(["--root", str(tree), "--in-process", "--consent-reference", "F-1"]) == 0
    out = capsys.readouterr().out
    assert "persons created=2" in out and "enrolled=3" in out
    assert len(db.scalars(select(PersonImage)).all()) == 3
    assert (
        script.main(["--root", str(tree), "--in-process", "--json", "--consent-reference", "F-1"])
        == 0
    )
    assert '"images_duplicate": 3' in capsys.readouterr().out
    assert db.scalars(select(Person).where(Person.person_code == "S1")).one().name == "Asha Patel"


def test_in_process_failure_exit_code(script, tmp_path, db, fake_engine, fake_store, capsys):
    d = tmp_path / "students" / "S9_No_Face"
    d.mkdir(parents=True)
    (d / "a.jpg").write_bytes(make_image(1, faces=0))
    assert script.main(["--root", str(tmp_path), "--in-process", "--consent-reference", "F-1"]) == 1
    assert "NO_FACE_DETECTED" in capsys.readouterr().out


def test_http_mode(
    script, tree, client, admin_headers, db, fake_engine, fake_store, monkeypatch, capsys
):
    token = admin_headers["Authorization"].removeprefix("Bearer ")

    def fake_client(*a, **kw):
        return TestClient(app)

    monkeypatch.setattr(httpx, "Client", fake_client)
    argv = [
        "--root",
        str(tree),
        "--base-url",
        "http://testserver",
        "--token",
        token,
        "--consent-reference",
        "F-1",
    ]
    assert script.main(argv) == 0
    assert "persons created=2" in capsys.readouterr().out
    assert len(db.scalars(select(PersonImage)).all()) == 3
    assert script.main(argv) == 0  # idempotent through the API as well
    out = capsys.readouterr().out
    assert "persons created=0 existing=2" in out and "duplicate=3" in out


def test_missing_root(script, tmp_path):
    assert script.main(["--root", str(tmp_path / "nope")]) == 2


def test_http_mode_image_limit_skips_like_in_process(
    script, tmp_path, client, admin_headers, db, fake_engine, fake_store, monkeypatch, capsys
):
    token = admin_headers["Authorization"].removeprefix("Bearer ")
    monkeypatch.setattr(httpx, "Client", lambda *a, **kw: TestClient(app))
    d = tmp_path / "students" / "S7_Seven"
    d.mkdir(parents=True)
    for i in range(7):
        (d / f"{i}.jpg").write_bytes(make_image(7000 + i))
    argv = [
        "--root",
        str(tmp_path),
        "--base-url",
        "http://t",
        "--token",
        token,
        "--consent-reference",
        "FORM-1",
        "--json",
    ]
    assert script.main(argv) == 0
    out = capsys.readouterr().out
    assert '"images_enrolled": 5' in out and '"images_skipped_limit": 2' in out
    p = db.scalars(select(Person).where(Person.person_code == "S7")).one()
    assert p.consent_reference == "FORM-1" and p.consent_recorded_at is not None
