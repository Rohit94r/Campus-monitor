"""opencv_sface engine: OpenCV YuNet detection + SFace embeddings (license-clean, CPU only).

Embeddings (128 x float32, L2-normalised) are persisted in `face_embeddings` and searched in
memory (see sface_index). Native score = cosine similarity, mapped to the normalised confidence
with `calibrate(cos, SFACE_COSINE_ANCHOR)`.
"""

from __future__ import annotations

import threading
import uuid

import cv2
import numpy as np
from sqlalchemy import delete, select

from app.core.config import Settings
from app.core.db import session_scope
from app.core.logging import get_logger
from app.models import FaceEmbedding, Person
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
from app.recognition.models_fetch import resolve_model
from app.recognition.quality import decode_image
from app.recognition.sface_index import (
    VERSION_KEY,
    SFaceIndex,
    embedding_to_bytes,
    normalize,
)

log = get_logger(__name__)

MODEL_NAME = "sface_2021dec"
MAX_DETECT_SIDE = 1280  # larger images are downscaled for detection only
SMALL_CROP_SIDE = 256  # pre-cropped faces up to this size get the pad-and-redetect fallback


class SFaceEngine(RecognitionEngine):
    name = "opencv_sface"

    def __init__(self, settings: Settings, redis_getter=None):
        self.settings = settings
        self._lock = threading.Lock()  # cv2 detector/recognizer are stateful, not thread-safe
        self._detector = None
        self._recognizer = None
        self._redis_getter = redis_getter
        self._redis = None
        self._local_version = 0
        self.index = SFaceIndex(self._load_rows, self._get_version)

    # ------------------------------------------------------------ lazy resources
    def _ensure_models(self) -> None:
        if self._detector is not None:
            return
        with self._lock:
            if self._detector is not None:
                return
            s = self.settings
            det_path = resolve_model(s.yunet_model_path, s.models_dir)
            rec_path = resolve_model(s.sface_model_path, s.models_dir)
            try:
                recognizer = cv2.FaceRecognizerSF.create(rec_path, "")
                detector = cv2.FaceDetectorYN.create(
                    det_path, "", (320, 320), s.yunet_score_threshold, 0.3, 5000
                )
            except cv2.error as exc:
                raise EngineError(f"cannot load face models: {exc}") from exc
            self._recognizer = recognizer
            self._detector = detector

    def _get_redis(self):
        if self._redis is None:
            if self._redis_getter is not None:
                self._redis = self._redis_getter()
            else:
                from app.core.deps import get_redis

                self._redis = get_redis()
        return self._redis

    def _get_version(self) -> str | None:
        try:
            v = self._get_redis().get(VERSION_KEY)
            return v.decode() if isinstance(v, bytes) else (str(v) if v is not None else "0")
        except Exception:
            return f"local-{self._local_version}"

    def _bump_version(self) -> None:
        self._local_version += 1
        self.index.mark_stale()
        try:
            self._get_redis().incr(VERSION_KEY)
        except Exception as exc:
            log.warning("faceindex_version_bump_failed", error=str(exc))

    @staticmethod
    def _load_rows() -> list[tuple[str, str, bytes]]:
        with session_scope() as db:
            rows = db.execute(
                select(FaceEmbedding.id, Person.person_code, FaceEmbedding.embedding)
                .join(Person, Person.id == FaceEmbedding.person_id)
                .where(FaceEmbedding.model == MODEL_NAME)
            ).all()
            return [(str(i), code, bytes(blob)) for i, code, blob in rows]

    # ------------------------------------------------------------ detection
    def _detect_raw(self, img: np.ndarray) -> np.ndarray:
        """Returns YuNet rows (N x 15) in `img` coordinates, largest face first."""
        self._ensure_models()
        h, w = img.shape[:2]
        scale = min(1.0, MAX_DETECT_SIDE / max(h, w))
        work = cv2.resize(img, (int(w * scale), int(h * scale))) if scale < 1.0 else img
        with self._lock:
            self._detector.setInputSize((work.shape[1], work.shape[0]))
            _, faces = self._detector.detect(work)
        if faces is None or len(faces) == 0:
            return np.zeros((0, 15), dtype=np.float32)
        faces = np.asarray(faces, dtype=np.float32).copy()
        if scale < 1.0:
            faces[:, :14] /= scale
        order = np.argsort(-(faces[:, 2] * faces[:, 3]))
        return faces[order]

    def _prepare(self, image_bytes: bytes) -> tuple[np.ndarray, np.ndarray, tuple[int, int]]:
        """Decode + detect. Returns (image_used, rows, (pad_x, pad_y))."""
        img = decode_image(image_bytes)
        rows = self._detect_raw(img)
        pad = (0, 0)
        if len(rows) == 0 and max(img.shape[:2]) <= SMALL_CROP_SIDE:
            h, w = img.shape[:2]
            px, py = max(w // 2, 16), max(h // 2, 16)
            padded = cv2.copyMakeBorder(img, py, py, px, px, cv2.BORDER_REPLICATE)
            rows = self._detect_raw(padded)
            if len(rows):
                img, pad = padded, (px, py)
        return img, rows, pad

    @staticmethod
    def _row_to_face(row: np.ndarray, pad: tuple[int, int]) -> DetectedFace:
        x, y, w, h = (float(v) for v in row[:4])
        x, y = x - pad[0], y - pad[1]
        lm = [(float(row[4 + 2 * i]) - pad[0], float(row[5 + 2 * i]) - pad[1]) for i in range(5)]
        return DetectedFace(
            bbox=BBox(int(round(x)), int(round(y)), int(round(w)), int(round(h))),
            score=float(row[14]),
            landmarks=lm,
        )

    def _embed(self, img: np.ndarray, row: np.ndarray) -> np.ndarray:
        with self._lock:
            aligned = self._recognizer.alignCrop(img, row)
            feat = self._recognizer.feature(aligned)
        return normalize(feat)

    # ------------------------------------------------------------ interface
    def detect(self, image_bytes: bytes) -> list[DetectedFace]:
        _, rows, pad = self._prepare(image_bytes)
        return [self._row_to_face(r, pad) for r in rows]

    def enroll_face(self, subject_key: str, image_bytes: bytes) -> str:
        img, rows, _ = self._prepare(image_bytes)
        if len(rows) == 0:
            raise NoFaceError("no face detected in enrollment image")
        if len(rows) > 1:
            # Tolerate stray tiny detections: only reject when a second face is comparable in size.
            a0, a1 = rows[0][2] * rows[0][3], rows[1][2] * rows[1][3]
            if a1 > 0.35 * a0:
                raise MultipleFacesError(f"{len(rows)} faces detected; exactly one required")
        emb = self._embed(img, rows[0])
        with session_scope() as db:
            person = db.execute(
                select(Person).where(Person.person_code == subject_key)
            ).scalar_one_or_none()
            if person is None:
                raise EngineError(f"unknown subject '{subject_key}': create the person first")
            face_id = uuid.uuid4()
            db.add(
                FaceEmbedding(
                    id=face_id,
                    person_id=person.id,
                    model=MODEL_NAME,
                    embedding=embedding_to_bytes(emb),
                )
            )
        self._bump_version()
        return str(face_id)

    def delete_face(self, engine_face_id: str) -> None:
        try:
            fid = uuid.UUID(str(engine_face_id))
        except ValueError:
            return
        with session_scope() as db:
            db.execute(delete(FaceEmbedding).where(FaceEmbedding.id == fid))
        self._bump_version()

    def delete_subject(self, subject_key: str) -> None:
        with session_scope() as db:
            pid = db.execute(
                select(Person.id).where(Person.person_code == subject_key)
            ).scalar_one_or_none()
            if pid is not None:
                db.execute(delete(FaceEmbedding).where(FaceEmbedding.person_id == pid))
        self._bump_version()

    def identify(
        self, image_bytes: bytes, top_k: int = 3
    ) -> list[tuple[DetectedFace, list[Candidate]]]:
        img, rows, pad = self._prepare(image_bytes)
        anchor = self.settings.sface_cosine_anchor
        out: list[tuple[DetectedFace, list[Candidate]]] = []
        for row in rows:
            face = self._row_to_face(row, pad)
            emb = self._embed(img, row)
            cands = [
                Candidate(
                    subject_key=code,
                    confidence=calibrate(cos, anchor),
                    native_score=float(cos),
                    bbox=face.bbox,
                )
                for code, cos in self.index.search(emb, top_k)
                if cos > 0
            ]
            out.append((face, cands))
        return out

    def gallery_size(self) -> int | None:
        self.index.ensure_fresh()
        return len(self.index)

    def embed_largest(self, image_bytes: bytes) -> np.ndarray | None:
        """Helper for tests/tools: embedding of the largest face (never persisted)."""
        img, rows, _ = self._prepare(image_bytes)
        return self._embed(img, rows[0]) if len(rows) else None

    def health(self) -> dict:
        try:
            self._ensure_models()
            self.index.ensure_fresh()
            return {
                "ok": True,
                "engine": self.name,
                "detail": f"models loaded; {len(self.index)} embeddings indexed",
            }
        except Exception as exc:
            return {"ok": False, "engine": self.name, "detail": str(exc)[:200]}
