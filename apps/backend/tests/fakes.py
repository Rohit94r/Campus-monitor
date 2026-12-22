"""Test doubles shared by backend-recognition tests."""

from __future__ import annotations

import cv2
import numpy as np

from app.recognition.base import BBox, Candidate, DetectedFace, NoFaceError, RecognitionEngine


def noisy_jpeg(w: int = 320, h: int = 320, seed: int = 0) -> bytes:
    """High-frequency image: passes the blur filter."""
    rng = np.random.default_rng(seed)
    img = rng.integers(0, 255, (h, w, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return buf.tobytes()


class FakeEngine(RecognitionEngine):
    name = "opencv_sface"

    def __init__(self, faces=None, error=None):
        # faces: list[(DetectedFace, list[Candidate])]
        self.faces = faces if faces is not None else []
        self.error = error
        self.calls = 0

    def set(self, code: str | None, conf: float, bbox=BBox(40, 40, 200, 200)):
        cands = [Candidate(code, conf, conf, bbox)] if code else []
        self.faces = [(DetectedFace(bbox, 0.95), cands)]

    def identify(self, image_bytes, top_k=3):
        self.calls += 1
        if self.error:
            raise self.error
        return self.faces

    def detect(self, image_bytes):
        return [f for f, _ in self.faces]

    def enroll_face(self, subject_key, image_bytes):
        raise NoFaceError()

    def delete_face(self, engine_face_id):
        pass

    def delete_subject(self, subject_key):
        pass

    def health(self):
        return {"ok": True, "engine": self.name, "detail": "fake"}
