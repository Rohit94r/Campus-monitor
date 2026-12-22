import threading
import time

from worker.backend_client import BackendUnavailable
from worker.capture import CaptureWorker
from worker.config import Settings
from worker.pipeline import FramePipeline
from worker.supervisor import Supervisor


class FakeWorker(threading.Thread):
    started: list = []

    def __init__(self, cam):
        super().__init__(daemon=True)
        self.cam = cam
        self.ev = threading.Event()

    def run(self):
        self.ev.wait()

    def stop(self):
        self.ev.set()

    def snapshot(self):
        return {"status": "online"}


class FakeClient:
    def __init__(self):
        self.cams = []
        self.fail = False

    def get_cameras(self):
        if self.fail:
            raise BackendUnavailable("down")
        return self.cams


def cam(i, url="rtsp://x/1", active=True):
    return {"id": f"c{i}", "name": f"cam{i}", "rtsp_url": url, "active": active}


def test_start_stop_restart_on_url_change():
    cl = FakeClient()
    made = []

    def factory(c):
        w = FakeWorker(c)
        made.append(w)
        return w

    sup = Supervisor(cl, Settings(), factory)
    cl.cams = [cam(1), cam(2)]
    sup.sync()
    assert set(sup.workers) == {"c1", "c2"} and len(made) == 2
    sup.sync()  # idempotent
    assert len(made) == 2

    cl.cams = [cam(1, url="rtsp://x/other"), cam(3, active=False)]
    sup.sync()
    assert set(sup.workers) == {"c1"}
    assert made[0].ev.is_set() and not made[0].is_alive()  # c1 restarted
    assert made[1].ev.is_set()  # c2 removed
    assert len(made) == 3 and made[2].cam["rtsp_url"] == "rtsp://x/other"
    assert sup.snapshots() == {"c1": {"status": "online"}}

    cl.fail = True  # backend outage keeps running cameras
    sup.sync()
    assert set(sup.workers) == {"c1"}
    sup.shutdown()
    assert sup.workers == {} and not made[2].is_alive()


def test_dead_thread_restarted():
    cl = FakeClient()
    cl.cams = [cam(1)]
    made = []

    def factory(c):
        w = FakeWorker(c)
        made.append(w)
        return w

    sup = Supervisor(cl, Settings(), factory)
    sup.sync()
    made[0].stop()
    made[0].join()
    sup.sync()
    assert len(made) == 2
    sup.shutdown()


class FakeCap:
    def __init__(self, frames):
        self.n = frames
        self.released = False

    def isOpened(self):
        return True

    def get(self, _):
        return 1000.0 if False else 25.0

    def grab(self):
        if self.n <= 0:
            time.sleep(0.005)
            return True
        self.n -= 1
        return True

    def retrieve(self):
        import numpy as np

        return True, np.zeros((48, 64, 3), np.uint8)

    def release(self):
        self.released = True


class CountingDetector:
    def __init__(self):
        self.calls = 0

    def detect(self, frame):
        self.calls += 1
        return []


class NullSender:
    def send(self, args):
        return True


def test_capture_worker_with_fake_capture_start_stop():
    s = Settings(frame_sample_rate=50.0)
    det = CountingDetector()
    pipe = FramePipeline("c1", s, det, NullSender())
    caps = []

    def factory(url):
        c = FakeCap(10_000)
        caps.append(c)
        return c

    w = CaptureWorker(
        {"id": "c1xxxxxxxx", "rtsp_url": "rtsp://x/1", "config": {}},
        s,
        pipe,
        capture_factory=factory,
    )
    w.start()
    deadline = time.time() + 5
    while det.calls < 3 and time.time() < deadline:
        time.sleep(0.02)
    snap = w.snapshot()
    assert snap["status"] == "online" and snap["frames_processed"] >= 3
    w.stop()
    w.join(timeout=5)
    assert not w.is_alive() and caps[0].released
    assert w.snapshot()["status"] == "offline"


def test_capture_worker_reconnects_after_open_failure():
    s = Settings(frame_sample_rate=50.0, backoff_min=0.01, backoff_max=0.02)
    pipe = FramePipeline("c1", s, CountingDetector(), NullSender())
    attempts = []

    class Bad:
        def isOpened(self):
            return False

        def release(self):
            pass

    def factory(url):
        attempts.append(1)
        return Bad()

    w = CaptureWorker(
        {"id": "c1xxxxxxxx", "rtsp_url": "rtsp://x/1"}, s, pipe, capture_factory=factory
    )
    w.start()
    deadline = time.time() + 5
    while len(attempts) < 3 and time.time() < deadline:
        time.sleep(0.02)
    assert len(attempts) >= 3
    assert w.snapshot()["error"]
    w.stop()
    w.join(timeout=5)


def test_capture_recovery_is_logged_and_counted():
    from prometheus_client import REGISTRY

    s = Settings(frame_sample_rate=50.0, backoff_min=0.01, backoff_max=0.02)
    det = CountingDetector()
    pipe = FramePipeline("crec", s, det, NullSender())
    opens = []

    class DropsOnce(FakeCap):
        def __init__(self, drop):
            super().__init__(10_000)
            self.drop = drop

        def grab(self):
            if self.drop and self.n < 9_995:
                return False  # stream dies after a few frames
            return super().grab()

    def factory(url):
        opens.append(1)
        return DropsOnce(drop=len(opens) == 1)

    w = CaptureWorker(
        {"id": "crecxxxxxx", "rtsp_url": "rtsp://x/1"}, s, pipe, capture_factory=factory
    )
    w.start()
    deadline = time.time() + 5
    while (
        REGISTRY.get_sample_value("worker_reconnects_total", {"camera": "crecxxxxxx"}) is None
        and time.time() < deadline
    ):
        time.sleep(0.02)
    w.stop()
    w.join(timeout=5)
    assert len(opens) >= 2
    assert REGISTRY.get_sample_value("worker_reconnects_total", {"camera": "crecxxxxxx"}) == 1
    assert REGISTRY.get_sample_value("worker_detect_seconds_count", {"camera": "crec"}) >= 2


def test_restart_on_config_change():
    cl = FakeClient()
    made = []

    def factory(c):
        w = FakeWorker(c)
        w.camera_id = c["id"]
        made.append(w)
        return w

    sup = Supervisor(cl, Settings(), factory)
    cl.cams = [{**cam(1), "config": {"sample_rate": 1}}]
    sup.sync()
    cl.cams = [{**cam(1), "config": {"sample_rate": 2}}]
    sup.sync()
    assert len(made) == 2 and made[0].ev.is_set()
    sup.shutdown()
