"""Prometheus metrics (contracts s12).

NOTE (bootstrap): first working version; owned by backend-auth. Other modules import the
metric objects by these names and call `.labels(...).inc()/observe()`.
"""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS = Counter("http_requests_total", "HTTP requests", ["method", "path", "status"])
HTTP_DURATION = Histogram(
    "http_request_duration_seconds", "HTTP request latency", ["method", "path"]
)
RECOGNITIONS = Counter(
    "recognitions_total", "Recognition decisions", ["status", "source", "engine"]
)
RECOGNITION_LATENCY = Histogram(
    "recognition_latency_seconds", "Engine identify latency", ["engine"]
)
SIGHTINGS_DEDUPLICATED = Counter(
    "sightings_deduplicated_total", "Sighting hits merged by dedup window"
)
REVIEW_QUEUE_SIZE = Gauge("review_queue_size", "Sightings awaiting review")
LOGIN_FAILURES = Counter("login_failures_total", "Failed logins")
ENGINE_UP = Gauge("engine_up", "1 if the recognition engine is healthy", ["engine"])
SNAPSHOT_VIEWS = Counter("snapshot_views_total", "Snapshot views served")
AUDIT_EVENTS = Counter("audit_events_total", "Audit log entries written", ["action"])
RETENTION_DELETED = Counter("retention_deleted_total", "Rows/objects purged by retention", ["kind"])
FACES_DISCARDED = Counter(
    "faces_discarded_total",
    "Unknown / needs_review faces dropped without storage (camera unknown_policy=discard)",
    ["camera_id"],
)
