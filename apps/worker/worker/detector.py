"""YuNet face detection via cv2.FaceDetectorYN, plus model download/verification."""

from __future__ import annotations

import hashlib
import os
import tempfile
import urllib.request
from dataclasses import dataclass

import cv2
import numpy as np

from .logging import get_logger

log = get_logger("worker.detector")

# Same sources/hashes as docs/research-notes.md. Files are Git LFS: use github.com/.../raw/ URL.
MODELS = {
    "face_detection_yunet_2023mar.onnx": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
        "face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
}


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_model(path: str) -> str:
    """Return path to a verified model, downloading it if missing and the name is known."""
    name = os.path.basename(path)
    expected = MODELS.get(name)
    if os.path.exists(path):
        if expected and _sha256(path) != expected[1]:
            raise RuntimeError(f"model {path} has unexpected SHA-256")
        return path
    if not expected:
        raise FileNotFoundError(f"model not found: {path}")
    url, sha = expected
    log.info("model_download", name=name)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".")
    os.close(fd)
    try:
        urllib.request.urlretrieve(url, tmp)  # noqa: S310 - fixed https URL
        if _sha256(tmp) != sha:
            raise RuntimeError(f"SHA-256 mismatch for downloaded {name}")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return path


@dataclass(frozen=True)
class Face:
    x: float
    y: float
    w: float
    h: float
    score: float
    landmarks: np.ndarray  # 5x2: right eye, left eye, nose, right mouth, left mouth

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (self.x, self.y, self.w, self.h)


class FaceDetector:
    """One instance per capture thread (cv2.FaceDetectorYN is not thread-safe)."""

    def __init__(self, model_path: str, score_threshold: float = 0.8, max_side: int = 960):
        self.max_side = max_side
        self._det = cv2.FaceDetectorYN.create(
            model_path, "", (320, 320), score_threshold, 0.3, 5000
        )
        self._size: tuple[int, int] | None = None

    def detect(self, frame: np.ndarray) -> list[Face]:
        h, w = frame.shape[:2]
        scale = 1.0
        img = frame
        if self.max_side and max(h, w) > self.max_side:
            scale = self.max_side / max(h, w)
            img = cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
        ih, iw = img.shape[:2]
        if self._size != (iw, ih):
            self._det.setInputSize((iw, ih))
            self._size = (iw, ih)
        _, rows = self._det.detect(img)
        faces: list[Face] = []
        if rows is None:
            return faces
        for r in rows:
            r = np.asarray(r, dtype=np.float64)
            lm = r[4:14].reshape(5, 2) / scale
            x, y, bw, bh = (r[:4] / scale).tolist()
            faces.append(Face(x, y, bw, bh, float(r[14]), lm))
        return faces
