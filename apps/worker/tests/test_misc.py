import os
import time

import fakeredis
import numpy as np
from rq import Queue

from worker.config import load_settings
from worker.healthcheck import check
from worker.pipeline import RqSender


def test_config_builds_redis_url(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("REDIS_HOST", "redis")
    monkeypatch.setenv("REDIS_PASSWORD", "p@ss/1")
    assert load_settings().redis_url == "redis://:p%40ss%2F1@redis:6379/0"
    assert "rtsp_transport;tcp" in load_settings().ffmpeg_capture_options


def test_healthcheck(tmp_path):
    f = tmp_path / "alive"
    assert not check(str(f))
    f.touch()
    assert check(str(f))
    old = time.time() - 120
    os.utime(f, (old, old))
    assert not check(str(f))


def test_rq_sender_enqueues_and_backpressure():
    q = Queue("recognition", connection=fakeredis.FakeRedis())
    s = RqSender(q, max_len=1)
    args = dict(
        camera_id="c",
        track_id="c:1",
        bbox=(1, 2, 3, 4),
        frame_ts_iso="x",
        quality={},
        crop_jpeg=b"j",
        frame_size=(1, 1),
    )
    assert s.send(args) and s.send(args)  # len 0 then 1 (not > 1)
    assert not s.send(args)  # len 2 > 1 -> dropped
    assert len(q) == 2
    assert q.jobs[0].func_name == "worker.jobs.recognize_crop"


def test_detector_loads_if_model_available():
    import pytest

    from worker.detector import FaceDetector

    path = os.environ.get("YUNET_MODEL_PATH") or "../../models/face_detection_yunet_2023mar.onnx"
    if not os.path.exists(path):
        pytest.skip("YuNet model not present")
    assert FaceDetector(path).detect(np.zeros((240, 320, 3), np.uint8)) == []


def test_recognize_crop_rounds_fractional_bbox():
    from worker.jobs import recognize_crop

    seen = {}

    class C:
        def post_crop(self, jpeg, meta):
            seen.update(meta)
            return {"status": "ok"}

    recognize_crop("c", "t", (10.6, 20.4, 30.5, 40.49), "2024-01-01T00:00:00Z", {}, b"x", client=C())
    assert seen["bbox"] == {"x": 11, "y": 20, "w": 30, "h": 40}
    assert all(type(v) is int for v in seen["bbox"].values())
