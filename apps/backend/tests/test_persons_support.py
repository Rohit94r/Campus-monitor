"""Shared fakes for the people-module tests (no tests in this file).

FakeEngine: deterministic recognition engine. Image bytes carry the scenario:
  make_image(seed)            -> valid JPEG with exactly one 200x200 face
  make_image(seed, faces=0)   -> no face           make_image(seed, faces=2) -> two faces
  make_image(seed, size=30)   -> face too small
The "face count / size" are encoded in a tiny registry keyed by sha256 of the bytes.
"""

from __future__ import annotations

import hashlib
import io

import pytest
from PIL import Image

from app.recognition.base import (
    BBox,
    Candidate,
    DetectedFace,
    EngineError,
    MultipleFacesError,
    NoFaceError,
    RecognitionEngine,
)

_SCENARIOS: dict[str, tuple[int, int]] = {}  # sha -> (faces, face_size)


def make_image(seed: int = 0, *, faces: int = 1, size: int = 200, fmt: str = "JPEG") -> bytes:
    img = Image.new("RGB", (320, 320), (seed % 256, (seed * 7) % 256, (seed * 13) % 256))
    px = img.load()
    for i in range(0, 320, 16):  # make bytes differ per seed even if colours collide
        px[i % 320, (i * (seed + 1)) % 320] = (255, seed % 256, 0)
    buf = io.BytesIO()
    img.save(buf, fmt)
    data = buf.getvalue()
    _SCENARIOS[hashlib.sha256(data).hexdigest()] = (faces, size)
    return data


class FakeEngine(RecognitionEngine):
    name = "fake"

    def __init__(self):
        self.faces: dict[str, str] = {}  # face_id -> subject
        self.by_sha: dict[str, str] = {}  # image sha -> subject (so identify can "recognize")
        self.deleted_subjects: list[str] = []
        self.deleted_faces: list[str] = []
        self.down = False
        self.counter = 0

    def _scenario(self, data: bytes) -> tuple[int, int]:
        return _SCENARIOS.get(hashlib.sha256(data).hexdigest(), (1, 200))

    def detect(self, image_bytes):
        if self.down:
            raise EngineError("engine down")
        n, size = self._scenario(image_bytes)
        return [DetectedFace(BBox(10, 10, size, size), 0.99) for _ in range(n)]

    def enroll_face(self, subject_key, image_bytes):
        if self.down:
            raise EngineError("engine down")
        n, _ = self._scenario(image_bytes)
        if n == 0:
            raise NoFaceError("no face")
        if n > 1:
            raise MultipleFacesError("multiple")
        self.counter += 1
        face_id = f"face-{self.counter}"
        self.faces[face_id] = subject_key
        self.by_sha[hashlib.sha256(image_bytes).hexdigest()] = subject_key
        return face_id

    def delete_face(self, engine_face_id):
        self.faces.pop(engine_face_id, None)
        self.deleted_faces.append(engine_face_id)

    def delete_subject(self, subject_key):
        if self.down:
            raise EngineError("engine down")
        self.deleted_subjects.append(subject_key)
        for fid in [f for f, s in self.faces.items() if s == subject_key]:
            del self.faces[fid]

    def identify(self, image_bytes, top_k=3):
        faces = self.detect(image_bytes)
        subject = self.by_sha.get(hashlib.sha256(image_bytes).hexdigest())
        cands = [Candidate(subject, 0.95, 0.95, None)] if subject else []
        return [(f, cands) for f in faces]

    def health(self):
        return {"ok": not self.down, "engine": self.name, "detail": ""}


class FakeStore:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def put(self, key, data, content_type="image/jpeg"):
        self.objects[key] = data
        return key

    def get(self, key):
        if key not in self.objects:
            raise FileNotFoundError(key)
        return self.objects[key]

    def exists(self, key):
        return key in self.objects

    def delete(self, key):
        self.objects.pop(key, None)

    def delete_prefix(self, prefix):
        keys = [k for k in self.objects if k.startswith(prefix)]
        for k in keys:
            del self.objects[k]
        return len(keys)


@pytest.fixture
def fake_engine(monkeypatch):
    eng = FakeEngine()
    for mod in ("persons", "enrollment", "stats"):
        monkeypatch.setattr(f"app.services.{mod}.get_engine_", lambda eng=eng: eng)
    from app.services import stats

    stats.reset_engine_cache()
    return eng


@pytest.fixture
def fake_store(monkeypatch):
    store = FakeStore()
    for mod in ("persons", "enrollment"):
        monkeypatch.setattr(f"app.services.{mod}.get_store", lambda store=store: store)
    return store


@pytest.fixture
def people_env(fake_engine, fake_store):
    return fake_engine, fake_store


def counts_by(db, model):
    from sqlalchemy import func, select

    return db.scalar(select(func.count()).select_from(model))


__all__ = [
    "make_image",
    "FakeEngine",
    "FakeStore",
    "fake_engine",
    "fake_store",
    "people_env",
    "counts_by",
]
