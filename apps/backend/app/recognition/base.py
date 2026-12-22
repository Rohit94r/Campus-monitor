"""Recognition engine interface + confidence calibration (docs/contracts.md s3 and s6).

Owned by backend-recognition after bootstrap. The signatures below are binding.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

CONF_ANCHOR = 0.80  # fixed constant, NOT MATCH_THRESHOLD (changing MATCH must not recalibrate)


def calibrate(native: float, anchor: float) -> float:
    """Piecewise linear: 0->0, anchor->0.80, 1->1; clamped to [0,1]."""
    if native <= 0:
        return 0.0
    if native >= 1:
        return 1.0
    if native < anchor:
        return CONF_ANCHOR * native / anchor
    return CONF_ANCHOR + (1 - CONF_ANCHOR) * (native - anchor) / (1 - anchor)


@dataclass(frozen=True)
class BBox:
    x: int
    y: int
    w: int
    h: int


@dataclass
class DetectedFace:
    bbox: BBox
    score: float
    landmarks: list[tuple[float, float]] | None = None  # 5 points


@dataclass
class Candidate:
    subject_key: str  # persons.person_code
    confidence: float  # normalized [0,1]
    native_score: float
    bbox: BBox | None = None


class EngineError(Exception):
    """Engine failure (unavailable, bad response)."""


class NoFaceError(EngineError):
    pass


class MultipleFacesError(EngineError):
    """enroll_face requires exactly one face."""


class RecognitionEngine(ABC):
    name: str  # 'compreface' | 'opencv_sface'

    @abstractmethod
    def enroll_face(self, subject_key: str, image_bytes: bytes) -> str:
        """Returns engine_face_id. Raises NoFaceError / MultipleFacesError."""

    @abstractmethod
    def delete_face(self, engine_face_id: str) -> None:
        """Idempotent."""

    @abstractmethod
    def delete_subject(self, subject_key: str) -> None:
        """Idempotent; removes all faces of the subject."""

    @abstractmethod
    def identify(
        self, image_bytes: bytes, top_k: int = 3
    ) -> list[tuple[DetectedFace, list[Candidate]]]:
        """One entry per detected face (largest first); candidates sorted desc by confidence."""

    def gallery_size(self) -> int | None:
        """Number of enrolled face vectors the engine can currently search, or None if the engine
        cannot tell cheaply (e.g. a remote service)."""
        return None

    @abstractmethod
    def detect(self, image_bytes: bytes) -> list[DetectedFace]: ...

    @abstractmethod
    def health(self) -> dict:
        """{"ok": bool, "engine": name, "detail": str}"""
