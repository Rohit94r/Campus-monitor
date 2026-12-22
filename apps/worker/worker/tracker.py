"""Greedy IoU tracker that picks the best-quality crop per track and rate-limits sends.

Pure logic (no OpenCV) so it is easy to test. Time is passed in explicitly (seconds, any
monotonic origin).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

BBox = tuple[float, float, float, float]  # x, y, w, h


def iou(a: BBox, b: BBox) -> float:
    ax2, ay2, bx2, by2 = a[0] + a[2], a[1] + a[3], b[0] + b[2], b[1] + b[3]
    iw = min(ax2, bx2) - max(a[0], b[0])
    ih = min(ay2, by2) - max(a[1], b[1])
    if iw <= 0 or ih <= 0:
        return 0.0
    inter = iw * ih
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


@dataclass
class Detection:
    bbox: BBox
    quality: float | None = None  # None => failed quality filter (still tracked)
    payload: Any = None  # opaque (crop ndarray + metrics); only meaningful when quality set


@dataclass
class SendItem:
    track_id: str
    bbox: BBox
    quality: float
    payload: Any
    reason: str  # window | interval | track_end


@dataclass
class Track:
    id: str
    bbox: BBox
    created_at: float
    last_seen: float
    good_frames_since_send: int = 0
    best: Detection | None = None
    last_sent_at: float | None = None
    sends: int = 0
    _extra: dict = field(default_factory=dict)


class IoUTracker:
    def __init__(
        self,
        camera_id: str,
        *,
        iou_threshold: float = 0.3,
        max_age: float = 3.0,
        quality_window: int = 5,
        recognize_interval: float = 10.0,
    ):
        self.camera_id = camera_id
        self.iou_threshold = iou_threshold
        self.max_age = max_age
        self.quality_window = quality_window
        self.recognize_interval = recognize_interval
        self.tracks: dict[str, Track] = {}
        self._next = 1

    def _new_id(self) -> str:
        tid = f"{self.camera_id}:{self._next}"
        self._next += 1
        return tid

    def _assign(self, dets: list[Detection]) -> dict[int, str]:
        pairs = []
        for di, d in enumerate(dets):
            for tid, t in self.tracks.items():
                v = iou(d.bbox, t.bbox)
                if v >= self.iou_threshold:
                    pairs.append((v, di, tid))
        pairs.sort(key=lambda p: -p[0])
        used_d: set[int] = set()
        used_t: set[str] = set()
        out: dict[int, str] = {}
        for _, di, tid in pairs:
            if di in used_d or tid in used_t:
                continue
            used_d.add(di)
            used_t.add(tid)
            out[di] = tid
        return out

    def update(self, now: float, dets: list[Detection]) -> list[SendItem]:
        sends: list[SendItem] = []
        # expire stale tracks first (so a long gap never re-matches an old track),
        # flushing any never-sent best crop
        for tid in [k for k, t in self.tracks.items() if now - t.last_seen > self.max_age]:
            t = self.tracks.pop(tid)
            if t.best is not None and t.last_sent_at is None:
                sends.append(self._emit(t, now, "track_end"))
        matches = self._assign(dets)
        for di, d in enumerate(dets):
            tid = matches.get(di)
            if tid is None:
                tid = self._new_id()
                self.tracks[tid] = Track(id=tid, bbox=d.bbox, created_at=now, last_seen=now)
            t = self.tracks[tid]
            t.bbox = d.bbox
            t.last_seen = now
            if d.quality is not None:
                t.good_frames_since_send += 1
                if t.best is None or d.quality > (t.best.quality or 0.0):
                    t.best = d
            item = self._maybe_send(t, now)
            if item:
                sends.append(item)
        return sends

    def flush(self, now: float) -> list[SendItem]:
        """Flush never-sent tracks (used on shutdown / stream loss); already-sent ones are skipped."""
        out = []
        for t in list(self.tracks.values()):
            if t.best is not None and t.last_sent_at is None:
                out.append(self._emit(t, now, "track_end"))
        self.tracks.clear()
        return out

    def _maybe_send(self, t: Track, now: float) -> SendItem | None:
        if t.best is None:
            return None
        if t.last_sent_at is None:
            if t.good_frames_since_send >= self.quality_window:
                return self._emit(t, now, "window")
        elif now - t.last_sent_at >= self.recognize_interval:
            return self._emit(t, now, "interval")
        return None

    def _emit(self, t: Track, now: float, reason: str) -> SendItem:
        assert t.best is not None
        item = SendItem(t.id, t.best.bbox, float(t.best.quality or 0.0), t.best.payload, reason)
        t.best = None
        t.good_frames_since_send = 0
        t.last_sent_at = now
        t.sends += 1
        return item
