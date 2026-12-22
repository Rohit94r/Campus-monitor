"""Face quality filter. Mirrors backend quality semantics (kept duplicated on purpose)."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class QualityParams:
    min_face_size: int = 80
    blur_threshold: float = 60.0
    max_yaw_proxy: float = 0.45


@dataclass(frozen=True)
class QualityResult:
    ok: bool
    reason: str | None  # too_small | blurry | non_frontal | None
    score: float
    blur: float
    face_size: int
    yaw_proxy: float


def blur_score(crop_bgr: np.ndarray) -> float:
    """Variance of Laplacian on grayscale, resized to 112x112 for scale invariance."""
    if crop_bgr is None or crop_bgr.size == 0:
        return 0.0
    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY) if crop_bgr.ndim == 3 else crop_bgr
    gray = cv2.resize(gray, (112, 112), interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def yaw_proxy(landmarks: np.ndarray | None) -> float:
    """|nose_x - eye_mid_x| / inter-ocular distance. landmarks: 5x2 (re, le, nose, rm, lm)."""
    if landmarks is None:
        return 0.0
    re, le, nose = landmarks[0], landmarks[1], landmarks[2]
    iod = float(np.hypot(*(le - re)))
    if iod < 1e-6:
        return 1.0
    return float(abs(nose[0] - (re[0] + le[0]) / 2.0) / iod)


def assess(
    crop_bgr: np.ndarray,
    width: float,
    height: float,
    det_score: float,
    landmarks: np.ndarray | None,
    params: QualityParams,
) -> QualityResult:
    size = int(min(width, height))
    blur = blur_score(crop_bgr)
    yaw = yaw_proxy(landmarks)
    reason = None
    if size < params.min_face_size:
        reason = "too_small"
    elif blur < params.blur_threshold:
        reason = "blurry"
    elif yaw > params.max_yaw_proxy:
        reason = "non_frontal"
    score = (
        det_score
        * min(1.0, size / 160.0)
        * min(1.0, blur / (2.0 * params.blur_threshold) if params.blur_threshold > 0 else 1.0)
        * max(0.0, 1.0 - yaw)
    )
    return QualityResult(reason is None, reason, float(score), blur, size, yaw)
