"""RQ-schedulable retention job (owner: backend-auth).

* One-off / cron:   `python -m app.cli run-retention`   (preferred: host cron or compose profile)
* RQ:               `enqueue_retention(redis)`  -> queue "maintenance", function `run_retention_job`
* Self-scheduling:  `python -m app.jobs.retention --loop` sleeps until RETENTION_RUN_HOUR_UTC every
                    day and runs the job (useful as a tiny sidecar when cron is not available).
"""

from __future__ import annotations

import sys
import time
from datetime import UTC, datetime, timedelta

from app.core.config import get_settings
from app.core.db import session_scope
from app.core.deps import Principal
from app.core.logging import configure_logging, get_logger
from app.services.audit import log_action
from app.services.retention import run_retention

log = get_logger("app.jobs.retention")
QUEUE_NAME = "maintenance"


def run_retention_job(dry_run: bool = False) -> dict:
    """Execute the policy and write an audit entry. Safe to call from RQ, CLI or tests."""
    with session_scope() as db:
        report = run_retention(db, dry_run=dry_run)
        log_action(
            db,
            actor=Principal(id=None, username="system", role="system", is_service=True),
            action="retention.run",
            details={"dry_run": dry_run, **report.as_dict()},
        )
    return {"dry_run": dry_run, **report.as_dict()}


def enqueue_retention(redis_conn, dry_run: bool = False):
    from rq import Queue

    return Queue(QUEUE_NAME, connection=redis_conn).enqueue(
        "app.jobs.retention.run_retention_job", dry_run, job_timeout=3600
    )


def seconds_until(hour_utc: int, now: datetime | None = None) -> float:
    now = now or datetime.now(UTC)
    nxt = now.replace(hour=hour_utc % 24, minute=0, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return (nxt - now).total_seconds()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    s = get_settings()
    configure_logging(s.log_level, "retention")
    if "--loop" in argv:
        while True:
            time.sleep(seconds_until(s.retention_run_hour_utc))
            try:
                log.info("retention_job_done", **run_retention_job())
            except Exception as exc:  # noqa: BLE001
                log.error("retention_job_failed", error=str(exc))
    print(run_retention_job(dry_run="--dry-run" in argv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
