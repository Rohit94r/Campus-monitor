"""Heartbeat reporter: posts per-camera status to the backend and touches the alive file."""

from __future__ import annotations

import os
import threading
from pathlib import Path

from .backend_client import BackendClient, BackendError
from .logging import get_logger

log = get_logger("worker.heartbeat")


def touch_alive(path: str) -> None:
    try:
        Path(path).touch()
        os.utime(path, None)
    except OSError as e:
        log.warning("alive_touch_failed", error=str(e))


class HeartbeatLoop(threading.Thread):
    def __init__(self, supervisor, client: BackendClient, interval: float, alive_file: str):
        super().__init__(name="heartbeat", daemon=True)
        self.sup, self.client, self.interval, self.alive_file = (
            supervisor,
            client,
            interval,
            alive_file,
        )
        self._stop_evt = threading.Event()

    def stop(self) -> None:
        self._stop_evt.set()

    def beat_once(self) -> None:
        touch_alive(self.alive_file)
        for cam_id, snap in self.sup.snapshots().items():
            try:
                self.client.post_heartbeat(cam_id, snap)
            except BackendError as e:
                log.warning("heartbeat_failed", camera_id=cam_id, error=str(e))

    def run(self) -> None:
        while not self._stop_evt.is_set():
            try:
                self.beat_once()
            except Exception as e:
                log.warning("heartbeat_error", error=str(e))
            self._stop_evt.wait(self.interval)
