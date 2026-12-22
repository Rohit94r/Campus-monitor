"""Model file resolution: locate or download (checksum + size verified) the OpenCV Zoo ONNX files."""

from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path

import httpx

from app.core.logging import get_logger
from app.recognition.base import EngineError

log = get_logger(__name__)

_BASE = "https://github.com/opencv/opencv_zoo/raw/main/models"
MODELS = {
    "face_detection_yunet_2023mar.onnx": (
        f"{_BASE}/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        232_589,
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    "face_recognition_sface_2021dec.onnx": (
        f"{_BASE}/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        38_696_353,
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
}
_lock = threading.Lock()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _valid(path: Path, size: int, sha: str) -> bool:
    return path.is_file() and path.stat().st_size == size and _sha256(path) == sha


def _download(url: str, dest: Path, size: int, sha: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    n = 0
    with httpx.stream("GET", url, follow_redirects=True, timeout=120) as r:
        r.raise_for_status()
        with tmp.open("wb") as fh:
            for chunk in r.iter_bytes(1 << 16):
                fh.write(chunk)
                h.update(chunk)
                n += len(chunk)
    if n != size or h.hexdigest() != sha:
        tmp.unlink(missing_ok=True)
        raise EngineError(f"model download verification failed for {dest.name} (size={n})")
    tmp.replace(dest)


def resolve_model(configured_path: str, models_dir: str) -> str:
    """Return a verified local path for the model named by `configured_path`.

    Order: configured path -> MODELS_DIR/<name> -> download into MODELS_DIR (falling back to
    ~/.cache/campusface/models when MODELS_DIR is not writable, e.g. /models on a dev laptop).
    """
    name = Path(configured_path).name
    if name not in MODELS:
        if Path(configured_path).is_file():
            return configured_path  # custom model: trust the operator
        raise EngineError(f"unknown model '{name}' and file not found")
    url, size, sha = MODELS[name]
    candidates = [Path(configured_path), Path(models_dir) / name]
    cache = Path(os.path.expanduser("~/.cache/campusface/models")) / name
    with _lock:
        for c in [*candidates, cache]:
            if _valid(c, size, sha):
                return str(c)
        last_exc: Exception | None = None
        for dest in [Path(models_dir) / name, cache]:
            try:
                log.info("model_download", model=name, dest=str(dest))
                _download(url, dest, size, sha)
                return str(dest)
            except OSError as exc:  # not writable -> next location
                last_exc = exc
            except httpx.HTTPError as exc:
                raise EngineError(
                    f"cannot download {name}; run scripts/ops/fetch_models.sh ({exc})"
                ) from exc
        raise EngineError(f"cannot store model {name}: {last_exc}")
