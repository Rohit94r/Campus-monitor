"""Docker healthcheck: alive file must have been touched within 60 s."""

from __future__ import annotations

import os
import sys
import time


def check(path: str | None = None, max_age: float = 60.0) -> bool:
    path = path or os.environ.get("WORKER_ALIVE_FILE", "/tmp/worker.alive")
    try:
        return time.time() - os.stat(path).st_mtime < max_age
    except OSError:
        return False


if __name__ == "__main__":
    sys.exit(0 if check() else 1)
