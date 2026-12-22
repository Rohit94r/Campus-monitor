"""Image decoding + face quality helpers shared by engines and the mobile recognize path.

Semantics are mirrored in apps/worker/worker/quality.py (the worker must not import backend).
"""

from __future__ import annotations

import cv2
import numpy as np

from app.recognition.base import BBox, EngineError

BLUR_RESIZE = 112  # blur is measured on a fixed-size crop for scale invariance


def decode_image(data: bytes) -> np.ndarray:
    """Decode JPEG/PNG bytes to BGR (EXIF orientation honoured by OpenCV). Raises EngineError."""
    if not data:
        raise EngineError("empty image")
    arr = np.frombuffer(data, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None or img.size == 0:
        raise EngineError("image could not be decoded")
    return img


def encode_jpeg(img: np.ndarray, quality: int = 85) -> bytes:
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise EngineError("jpeg encoding failed")
    return buf.tobytes()


def blur_score(img_bgr_crop: np.ndarray) -> float:
    """Variance of the Laplacian of the grayscale crop resized to 112x112 (higher = sharper)."""
    if img_bgr_crop is None or img_bgr_crop.size == 0:
        return 0.0
    gray = (
        cv2.cvtColor(img_bgr_crop, cv2.COLOR_BGR2GRAY) if img_bgr_crop.ndim == 3 else img_bgr_crop
    )
    gray = cv2.resize(gray, (BLUR_RESIZE, BLUR_RESIZE), interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def face_size_ok(bbox: BBox, min_size: int) -> bool:
    return min(bbox.w, bbox.h) >= min_size


def crop_with_margin(img: np.ndarray, bbox: BBox, margin: float = 0.25) -> np.ndarray:
    """Crop bbox expanded by `margin` (fraction of w/h) on each side, clamped to the image."""
    h, w = img.shape[:2]
    mx, my = int(bbox.w * margin), int(bbox.h * margin)
    x0, y0 = max(0, bbox.x - mx), max(0, bbox.y - my)
    x1, y1 = min(w, bbox.x + bbox.w + mx), min(h, bbox.y + bbox.h + my)
    return img[y0:y1, x0:x1]


def clamp_bbox(bbox: BBox, width: int, height: int) -> BBox:
    x0, y0 = max(0, bbox.x), max(0, bbox.y)
    x1, y1 = min(width, bbox.x + bbox.w), min(height, bbox.y + bbox.h)
    return BBox(x0, y0, max(0, x1 - x0), max(0, y1 - y0))
