"""CompreFace engine (production default on the VPS): REST 1:N via the recognition service.

Endpoints used (header `x-api-key`):
  POST   /api/v1/recognition/subjects                  create subject (idempotent here)
  POST   /api/v1/recognition/faces?subject=&det_prob_threshold=   add example -> image_id
  DELETE /api/v1/recognition/faces/{image_id}
  DELETE /api/v1/recognition/subjects/{subject}
  POST   /api/v1/recognition/recognize?limit=0&prediction_count=&det_prob_threshold=
Native score = `similarity` (0..1) -> `calibrate(similarity, COMPREFACE_SIM_ANCHOR)`.
"""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import quote

import cv2
import httpx
import numpy as np

from app.core.config import Settings
from app.core.logging import get_logger
from app.recognition.base import (
    BBox,
    Candidate,
    DetectedFace,
    EngineError,
    MultipleFacesError,
    NoFaceError,
    RecognitionEngine,
    calibrate,
)

log = get_logger(__name__)

MAX_IMAGE_BYTES = 4_500_000  # CompreFace limit is 5 MB; larger uploads are downscaled
RETRIES = 2


class CompreFaceEngine(RecognitionEngine):
    name = "compreface"

    def __init__(
        self, settings: Settings, client: httpx.Client | None = None, backoff: float = 0.3
    ):
        self.settings = settings
        self.base = settings.compreface_url.rstrip("/")
        self.backoff = backoff
        self.client = client or httpx.Client(timeout=settings.compreface_timeout_seconds)

    # ------------------------------------------------------------ http plumbing
    def _headers(self, key: str | None = None) -> dict[str, str]:
        key = key or self.settings.compreface_recognition_api_key
        if not key:
            raise EngineError("COMPREFACE_RECOGNITION_API_KEY is not configured")
        return {"x-api-key": key}

    def _request(self, method: str, path: str, *, key: str | None = None, **kw) -> httpx.Response:
        """HTTP call with 2 retries (backoff) on timeouts / connection errors / 5xx."""
        url = f"{self.base}{path}"
        headers = self._headers(key)
        last: Exception | None = None
        for attempt in range(RETRIES + 1):
            try:
                resp = self.client.request(method, url, headers=headers, **kw)
                if resp.status_code >= 500 and attempt < RETRIES:
                    last = EngineError(f"CompreFace {resp.status_code}")
                else:
                    return resp
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last = exc
            if attempt < RETRIES:
                time.sleep(self.backoff * (2**attempt))
        raise EngineError(f"CompreFace unavailable: {last}") from last

    @staticmethod
    def _error_text(resp: httpx.Response) -> str:
        try:
            body = resp.json()
            return str(body.get("message") or body)
        except ValueError:
            return resp.text[:200]

    def _raise_for_face_error(self, resp: httpx.Response) -> None:
        msg = self._error_text(resp)
        low = msg.lower()
        if resp.status_code == 400 and "no face" in low:
            raise NoFaceError(msg)
        if resp.status_code == 400 and ("more than one" in low or "multiple" in low):
            raise MultipleFacesError(msg)
        raise EngineError(f"CompreFace error {resp.status_code}: {msg}")

    # ------------------------------------------------------------ image prep
    @staticmethod
    def _shrink(image_bytes: bytes) -> tuple[bytes, float]:
        """Downscale oversized images; returns (bytes, scale) with scale <= 1."""
        if len(image_bytes) <= MAX_IMAGE_BYTES:
            return image_bytes, 1.0
        img = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise EngineError("image could not be decoded")
        scale = min(1.0, 1920 / max(img.shape[:2]))
        if scale < 1.0:
            img = cv2.resize(img, (int(img.shape[1] * scale), int(img.shape[0] * scale)))
        ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
        if not ok:
            raise EngineError("jpeg encoding failed")
        return buf.tobytes(), scale

    @staticmethod
    def _box(box: dict[str, Any], scale: float) -> BBox:
        x0, y0 = box["x_min"] / scale, box["y_min"] / scale
        x1, y1 = box["x_max"] / scale, box["y_max"] / scale
        return BBox(int(round(x0)), int(round(y0)), int(round(x1 - x0)), int(round(y1 - y0)))

    # ------------------------------------------------------------ interface
    def _ensure_subject(self, subject_key: str) -> None:
        resp = self._request("POST", "/api/v1/recognition/subjects", json={"subject": subject_key})
        if resp.status_code in (200, 201):
            return
        if "already exist" in self._error_text(resp).lower():
            return
        raise EngineError(f"CompreFace create subject failed {resp.status_code}")

    def enroll_face(self, subject_key: str, image_bytes: bytes) -> str:
        data, _ = self._shrink(image_bytes)
        self._ensure_subject(subject_key)
        resp = self._request(
            "POST",
            "/api/v1/recognition/faces",
            params={
                "subject": subject_key,
                "det_prob_threshold": self.settings.compreface_det_prob_threshold,
            },
            files={"file": ("face.jpg", data, "image/jpeg")},
        )
        if resp.status_code not in (200, 201):
            self._raise_for_face_error(resp)
        try:
            return str(resp.json()["image_id"])
        except (ValueError, KeyError) as exc:
            raise EngineError("CompreFace add-face response missing image_id") from exc

    def delete_face(self, engine_face_id: str) -> None:
        resp = self._request("DELETE", f"/api/v1/recognition/faces/{quote(str(engine_face_id))}")
        if resp.status_code not in (200, 204, 404):
            raise EngineError(f"CompreFace delete face failed {resp.status_code}")

    def delete_subject(self, subject_key: str) -> None:
        resp = self._request(
            "DELETE", f"/api/v1/recognition/subjects/{quote(subject_key, safe='')}"
        )
        if resp.status_code not in (200, 204, 404):
            raise EngineError(f"CompreFace delete subject failed {resp.status_code}")

    def identify(
        self, image_bytes: bytes, top_k: int = 3
    ) -> list[tuple[DetectedFace, list[Candidate]]]:
        data, scale = self._shrink(image_bytes)
        params: dict[str, Any] = {
            "limit": 0,  # 0 = all faces in the image
            "prediction_count": max(1, top_k),
            "det_prob_threshold": self.settings.compreface_det_prob_threshold,
        }
        if self.settings.compreface_face_plugins:
            params["face_plugins"] = self.settings.compreface_face_plugins
        resp = self._request(
            "POST",
            "/api/v1/recognition/recognize",
            params=params,
            files={"file": ("image.jpg", data, "image/jpeg")},
        )
        if resp.status_code != 200:
            try:
                self._raise_for_face_error(resp)
            except NoFaceError:
                return []
        try:
            results = resp.json().get("result", [])
        except ValueError as exc:
            raise EngineError("CompreFace returned invalid JSON") from exc
        anchor = self.settings.compreface_sim_anchor
        out: list[tuple[DetectedFace, list[Candidate]]] = []
        for item in results:
            bbox = self._box(item["box"], scale)
            face = DetectedFace(bbox=bbox, score=float(item["box"].get("probability", 0.0)))
            cands = [
                Candidate(
                    subject_key=s["subject"],
                    confidence=calibrate(float(s["similarity"]), anchor),
                    native_score=float(s["similarity"]),
                    bbox=bbox,
                )
                for s in item.get("subjects", [])
            ]
            cands.sort(key=lambda c: c.confidence, reverse=True)
            out.append((face, cands[:top_k]))
        out.sort(key=lambda fc: fc[0].bbox.w * fc[0].bbox.h, reverse=True)
        return out

    def detect(self, image_bytes: bytes) -> list[DetectedFace]:
        det_key = self.settings.compreface_detection_api_key
        if not det_key:  # fall back to the recognition service (returns boxes as well)
            return [f for f, _ in self.identify(image_bytes, top_k=1)]
        data, scale = self._shrink(image_bytes)
        resp = self._request(
            "POST",
            "/api/v1/detection/detect",
            key=det_key,
            params={"det_prob_threshold": self.settings.compreface_det_prob_threshold},
            files={"file": ("image.jpg", data, "image/jpeg")},
        )
        if resp.status_code != 200:
            try:
                self._raise_for_face_error(resp)
            except NoFaceError:
                return []
        faces = [
            DetectedFace(
                bbox=self._box(r["box"], scale), score=float(r["box"].get("probability", 0.0))
            )
            for r in resp.json().get("result", [])
        ]
        faces.sort(key=lambda f: f.bbox.w * f.bbox.h, reverse=True)
        return faces

    def health(self) -> dict:
        if not self.settings.compreface_recognition_api_key:
            return {
                "ok": False,
                "engine": self.name,
                "detail": "COMPREFACE_RECOGNITION_API_KEY not configured",
            }
        try:
            resp = self.client.get(
                f"{self.base}/api/v1/recognition/subjects",
                headers=self._headers(),
                params={"page": 0, "size": 1},
                timeout=5,
            )
        except httpx.HTTPError as exc:
            return {"ok": False, "engine": self.name, "detail": f"unreachable: {exc}"[:200]}
        ok = resp.status_code == 200
        return {
            "ok": ok,
            "engine": self.name,
            "detail": "reachable" if ok else f"HTTP {resp.status_code}",
        }
