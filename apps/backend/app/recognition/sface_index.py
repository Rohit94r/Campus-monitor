"""In-memory face index for the opencv_sface engine.

N x 128 float32 matrix of L2-normalised embeddings + parallel arrays (person_code, face_id).
Loaded lazily from `face_embeddings`; reloaded when the Redis key `faceindex:version` changes
(INCR on every enroll/delete, polled at most once per second) so multiple gunicorn workers stay
consistent. Search = matrix @ query, best score per subject, top_k.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import numpy as np

from app.core.logging import get_logger

log = get_logger(__name__)

VERSION_KEY = "faceindex:version"
EMBED_DIM = 128


def normalize(vec: np.ndarray) -> np.ndarray:
    v = np.asarray(vec, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def embedding_to_bytes(vec: np.ndarray) -> bytes:
    return normalize(vec).astype("<f4").tobytes()


def embedding_from_bytes(data: bytes) -> np.ndarray:
    return np.frombuffer(data, dtype="<f4").astype(np.float32)


class SFaceIndex:
    def __init__(
        self,
        loader: Callable[[], list[tuple[str, str, bytes]]],
        version_getter: Callable[[], str | None] | None = None,
        check_interval: float = 1.0,
    ):
        """loader() -> [(face_id, person_code, embedding_bytes)]."""
        self._loader = loader
        self._version_getter = version_getter
        self._check_interval = check_interval
        self._lock = threading.RLock()
        self._matrix = np.zeros((0, EMBED_DIM), dtype=np.float32)
        self._codes: list[str] = []
        self._ids: list[str] = []
        self._loaded = False
        self._version: str | None = None
        self._last_check = 0.0

    def __len__(self) -> int:
        return len(self._codes)

    def reload(self) -> None:
        rows = self._loader()
        vecs, codes, ids = [], [], []
        for face_id, code, blob in rows:
            v = embedding_from_bytes(blob)
            if v.shape[0] != EMBED_DIM:
                log.warning("face_embedding_bad_shape", face_id=face_id)
                continue
            vecs.append(normalize(v))
            codes.append(code)
            ids.append(face_id)
        with self._lock:
            self._matrix = np.vstack(vecs) if vecs else np.zeros((0, EMBED_DIM), dtype=np.float32)
            self._codes, self._ids = codes, ids
            self._loaded = True

    def _current_version(self) -> str | None:
        if not self._version_getter:
            return None
        try:
            return self._version_getter()
        except Exception:  # Redis down: keep serving the in-memory index
            return self._version

    def mark_stale(self) -> None:
        with self._lock:
            self._loaded = False

    def ensure_fresh(self) -> None:
        now = time.monotonic()
        with self._lock:
            if self._loaded and now - self._last_check < self._check_interval:
                return
            self._last_check = now
            ver = self._current_version()
            if not self._loaded or ver != self._version:
                self.reload()
                self._version = ver

    def search(self, query: np.ndarray, top_k: int = 3) -> list[tuple[str, float]]:
        """Return [(person_code, cosine)] best-per-subject, sorted desc."""
        self.ensure_fresh()
        with self._lock:
            matrix, codes = self._matrix, self._codes
        if matrix.shape[0] == 0:
            return []
        scores = matrix @ normalize(query)
        best: dict[str, float] = {}
        for code, s in zip(codes, scores.tolist(), strict=True):
            if s > best.get(code, -2.0):
                best[code] = s
        return sorted(best.items(), key=lambda kv: kv[1], reverse=True)[:top_k]
