"""structlog JSON logging + request-id context (owner: backend-auth).

Everything (structlog and stdlib/uvicorn/gunicorn loggers) is rendered as one JSON object per line
on stdout with keys: ts, level, event, service, logger, request_id (when bound), ... Values under
secret-looking keys are redacted. Never log image bytes, tokens, passwords or embeddings.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog

_SENSITIVE = ("password", "token", "authorization", "secret", "embedding", "cookie", "api_key")


def _redact(_logger: Any, _method: str, event_dict: dict) -> dict:
    for key in list(event_dict):
        if key != "event" and any(s in key.lower() for s in _SENSITIVE):
            event_dict[key] = "[redacted]"
    return event_dict


def configure_logging(level: str = "INFO", service: str = "backend") -> None:
    lvl = getattr(logging, level.upper(), logging.INFO)

    def add_service(_l: Any, _m: str, event_dict: dict) -> dict:
        event_dict.setdefault("service", service)
        return event_dict

    shared: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True, key="ts"),
        add_service,
        _redact,
    ]
    structlog.configure(
        processors=[
            *shared,
            structlog.processors.format_exc_info,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared,
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.format_exc_info,
                structlog.processors.JSONRenderer(),
            ],
        )
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(lvl)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "gunicorn.error", "gunicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True


def get_logger(name: str | None = None):
    return structlog.get_logger(name)


def bind_request_context(**kw) -> None:
    structlog.contextvars.bind_contextvars(**kw)


def clear_request_context(*keys: str) -> None:
    structlog.contextvars.unbind_contextvars(*keys)
