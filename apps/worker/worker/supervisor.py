"""Camera supervisor: polls the backend camera list and runs one capture thread per camera."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from .backend_client import BackendClient, BackendError
from .config import Settings
from .logging import get_logger

log = get_logger("worker.supervisor")

WorkerFactory = Callable[[dict[str, Any]], Any]  # returns obj with start/stop/join/snapshot


class Supervisor:
    def __init__(self, client: BackendClient, settings: Settings, factory: WorkerFactory):
        self.client = client
        self.s = settings
        self.factory = factory
        self.workers: dict[str, Any] = {}
        self.urls: dict[str, str] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def sync(self) -> None:
        """One reconciliation pass. On backend failure keep the current set running."""
        try:
            cameras = self.client.get_cameras()
        except BackendError as e:
            log.warning("camera_list_failed", error=str(e))
            return
        wanted = {c["id"]: c for c in cameras if c.get("active", True) and c.get("rtsp_url")}
        with self._lock:
            for cid in list(self.workers):
                if cid not in wanted or self.urls[cid] != wanted[cid]["rtsp_url"]:
                    log.info("camera_stop", camera_id=cid)
                    self._stop_worker(cid)
            if len(wanted) > self.s.max_cameras:
                log.warning(
                    "too_many_cameras",
                    count=len(wanted),
                    recommended_max=self.s.max_cameras,
                    hint="expect frame lag on 4 vCPU; lower FRAME_SAMPLE_RATE or add workers/GPU",
                )
            for cid, cam in wanted.items():
                w = self.workers.get(cid)
                if w is not None and not w.is_alive():  # crashed thread: restart
                    self._stop_worker(cid)
                    w = None
                if w is None:
                    log.info("camera_start", camera_id=cid, name=cam.get("name"))
                    w = self.factory(cam)
                    self.workers[cid] = w
                    self.urls[cid] = cam["rtsp_url"]
                    w.start()

    def _stop_worker(self, cid: str) -> None:
        w = self.workers.pop(cid, None)
        self.urls.pop(cid, None)
        if w is not None:
            w.stop()
            w.join(timeout=10)

    def snapshots(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {cid: w.snapshot() for cid, w in self.workers.items()}

    def run(self, stop_event: threading.Event | None = None) -> None:
        ev = stop_event or self._stop
        self._stop = ev
        while not ev.is_set():
            self.sync()
            ev.wait(self.s.camera_refresh_seconds)
        self.shutdown()

    def stop(self) -> None:
        self._stop.set()

    def shutdown(self) -> None:
        with self._lock:
            for cid in list(self.workers):
                self.workers[cid].stop()
            for cid in list(self.workers):
                self.workers[cid].join(timeout=10)
            self.workers.clear()
            self.urls.clear()


if __name__ == "__main__":  # `python -m worker.supervisor`
    from .main import main

    main()
