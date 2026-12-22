from datetime import UTC, datetime

import numpy as np

from worker.config import Settings
from worker.detector import Face
from worker.pipeline import FramePipeline, crop_with_margin

LM = np.array([[40, 50], [80, 50], [60, 70], [45, 90], [75, 90]], dtype=float)


class FixedDetector:
    def __init__(self, faces):
        self.faces = faces

    def detect(self, frame):
        return self.faces


class ListSender:
    def __init__(self):
        self.jobs = []

    def send(self, a):
        self.jobs.append(a)
        return True


def frame():
    return np.random.default_rng(1).integers(0, 255, (480, 640, 3), dtype=np.uint8)


def test_crop_margin_clamped():
    f = frame()
    c = crop_with_margin(f, (10, 10, 100, 100), 0.25)
    assert c.shape[:2] == (135, 135)  # clamped on top/left
    assert crop_with_margin(f, (600, 440, 100, 100), 0.25).shape[0] <= 480


def test_pipeline_sends_after_window_and_dedups_by_track():
    s = Settings(track_quality_window=3, min_face_size=80, blur_threshold=60)
    face = Face(100, 100, 160, 160, 0.95, LM + 100)
    sender = ListSender()
    p = FramePipeline("cam1", s, FixedDetector([face]), sender)
    fr = frame()
    for i in range(10):
        p.process(fr, float(i) * 0.5, datetime(2026, 1, 1, tzinfo=UTC))
    assert len(sender.jobs) == 1  # one recognition for the whole 5 s presence
    j = sender.jobs[0]
    assert j["camera_id"] == "cam1" and j["track_id"] == "cam1:1"
    assert j["crop_jpeg"][:2] == b"\xff\xd8" and j["frame_size"] == (640, 480)
    assert j["quality"]["face_size"] == 160


def test_pipeline_rejects_small_face():
    s = Settings(track_quality_window=1, min_face_size=80)
    face = Face(100, 100, 40, 40, 0.95, LM)
    sender = ListSender()
    p = FramePipeline("cam1", s, FixedDetector([face]), sender)
    for i in range(5):
        st = p.process(frame(), float(i))
        assert st.faces == 1 and st.accepted == 0
    assert sender.jobs == []


def test_backpressure_counts_drop():
    s = Settings(track_quality_window=1)

    class Full:
        def send(self, a):
            return False

    p = FramePipeline("cam1", s, FixedDetector([Face(100, 100, 160, 160, 0.9, LM + 100)]), Full())
    assert p.process(frame(), 0.0).sent == 0
