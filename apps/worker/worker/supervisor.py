"""Camera supervisor: polls the backend camera list and runs one capture thread per camera."""

from __future__ import annotations

import json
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
        self.sigs: dict[str, tuple[str, str]] = {}
        self.stuck: list[Any] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()

    @staticmethod
    def _sig(cam: dict[str, Any]) -> tuple[str, str]:
        return (cam["rtsp_url"], json.dumps(cam.get("config") or {}, sort_keys=True, default=str))

    def sync(self) -> None:
        """One reconciliation pass. On backend failure keep the current set running."""
        try:
            cameras = self.client.get_cameras()
        except BackendError as e:
            log.warning("camera_list_failed", error=str(e))
            return
        wanted = {c["id"]: c for c in cameras if c.get("active", True) and c.get("rtsp_url")}
        to_join: list[Any] = []
        with self._lock:
            self._reap_stuck()
            for cid in list(self.workers):
                if cid not in wanted or self.sigs[cid] != self._sig(wanted[cid]):
                    log.info("camera_stop", camera_id=cid)
                    to_join.append(self._detach(cid))
            if len(wanted) > self.s.max_cameras:
                log.warning(
                    "too_many_cameras",
                    count=len(wanted),
                    recommended_max=self.s.max_cameras,
                    hint="expect frame lag on 4 vCPU; lower FRAME_SAMPLE_RATE or add workers/GPU",
                )
            for cid, w in list(self.workers.items()):
                if not w.is_alive():  # crashed thread: restart
                    to_join.append(self._detach(cid))
        # join outside the lock so snapshots()/heartbeats are never blocked
        for w in to_join:
            w.join(timeout=10)
            if w.is_alive():
                log.warning("capture_thread_stuck")
                with self._lock:
                    self.stuck.append(w)
        with self._lock:
            self._reap_stuck()
            for cid, cam in wanted.items():
                if cid in self.workers:
                    continue
                if self.stuck_for(cam):  # old thread for same camera still alive: wait
                    log.warning("camera_start_deferred_stuck_thread", camera_id=cid)
                    continue
                log.info("camera_start", camera_id=cid, name=cam.get("name"))
                w = self.factory(cam)
                self.workers[cid] = w
                self.sigs[cid] = self._sig(cam)
                w.start()

    def stuck_for(self, cam: dict[str, Any]) -> bool:
        return any(getattr(w, "camera_id", None) == cam["id"] for w in self.stuck)

    def _reap_stuck(self) -> None:
        self.stuck = [w for w in self.stuck if w.is_alive()]

    def _detach(self, cid: str) -> Any:
        w = self.workers.pop(cid)
        self.sigs.pop(cid, None)
        w.stop()
        return w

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
            ws = list(self.workers.values()) + list(self.stuck)
            self.workers.clear()
            self.sigs.clear()
        for w in ws:
            w.stop()
        for w in ws:
            w.join(timeout=10)


if __name__ == "__main__":  # `python -m worker.supervisor`
    from .main import main

    main()
