"""get_engine(settings) -> cached RecognitionEngine singleton.

Engines are imported lazily so a missing optional dependency of one engine never breaks the other.
Constructor contract: `CompreFaceEngine(settings)` and `SFaceEngine(settings)`.
"""

from __future__ import annotations

import threading

from app.core.config import Settings, get_settings
from app.recognition.base import EngineError, RecognitionEngine

_lock = threading.Lock()
_engine: RecognitionEngine | None = None
_engine_key: str | None = None


def build_engine(name: str, settings: Settings) -> RecognitionEngine:
    if name == "compreface":
        from app.recognition.compreface_engine import CompreFaceEngine

        return CompreFaceEngine(settings)
    if name in ("opencv_sface", "sface"):
        from app.recognition.sface_engine import SFaceEngine

        return SFaceEngine(settings)
    raise EngineError(f"unknown RECOGNITION_ENGINE '{name}' (expected compreface|opencv_sface)")


def get_engine(settings: Settings | None = None) -> RecognitionEngine:
    global _engine, _engine_key
    settings = settings or get_settings()
    with _lock:
        if _engine is None or _engine_key != settings.recognition_engine:
            _engine = build_engine(settings.recognition_engine, settings)
            _engine_key = settings.recognition_engine
        return _engine


def reset_engine() -> None:
    """Drop the cached engine (tests / config change)."""
    global _engine, _engine_key
    with _lock:
        _engine, _engine_key = None, None
