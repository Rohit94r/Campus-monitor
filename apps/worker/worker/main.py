"""Worker entry point: supervisor + capture threads + heartbeat + metrics."""

from __future__ import annotations

import signal
import threading

from redis import Redis
from rq import Queue

from . import metrics
from .backend_client import BackendClient
from .capture import CaptureWorker
from .config import Settings, get_settings
from .detector import FaceDetector, ensure_model
from .heartbeat import HeartbeatLoop, touch_alive
from .logging import configure_logging, get_logger
from .pipeline import FramePipeline, RqSender
from .supervisor import Supervisor


def build_factory(settings: Settings, sender):
    model_path = ensure_model(settings.yunet_model_path)

    def factory(camera: dict) -> CaptureWorker:
        det = FaceDetector(
            model_path, settings.yunet_score_threshold, settings.detect_max_side
        )  # one detector per thread
        cfg = camera.get("config") or {}
        pipe = FramePipeline(
            camera["id"], settings, det, sender, min_face_size=cfg.get("min_face_size")
        )
        return CaptureWorker(camera, settings, pipe)

    return factory


def main() -> None:
    s = get_settings()
    configure_logging(s.log_level, "worker")
    log = get_logger("worker.main")
    try:
        import cv2

        cv2.setNumThreads(1)  # we parallelise across cameras, not inside OpenCV
    except Exception:  # noqa: S110
        pass
    if not s.service_token:
        raise SystemExit("SERVICE_TOKEN is required")
    metrics.start_metrics_server(s.metrics_port)
    touch_alive(s.alive_file)
    redis = Redis.from_url(s.redis_url)
    sender = RqSender(Queue(s.rq_queue, connection=redis), s.max_queue_len)
    client = BackendClient.from_settings(s)
    sup = Supervisor(client, s, build_factory(s, sender))
    hb = HeartbeatLoop(sup, client, s.heartbeat_seconds, s.alive_file)
    stop = threading.Event()

    def _sig(signum, _frame):
        log.info("shutdown_signal", signum=signum)
        stop.set()

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)
    hb.start()
    log.info("worker_started", queue=s.rq_queue, backend=s.backend_url)
    sup.run(stop)  # blocks until stop; shuts capture threads down
    hb.stop()
    client.close()
    log.info("worker_exit")


if __name__ == "__main__":
    main()
