"""FastAPI application factory.

All REST routers are mounted under /api/v1 (routers declare full resource paths such as
"/persons/{id}"; do NOT add a prefix inside a router). /health, /health/ready, /metrics live at root.
"""

from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from slowapi.middleware import SlowAPIMiddleware

from app.api import (
    audit,
    auth,
    cameras,
    enrollment,
    internal,
    ops,
    persons,
    recognize,
    review,
    sightings,
    snapshots,
    stats,
    users,
)
from app.core.config import Settings, get_settings
from app.core.db import session_scope
from app.core.errors import install_error_handlers
from app.core.logging import (
    bind_request_context,
    clear_request_context,
    configure_logging,
    get_logger,
)
from app.core.metrics import HTTP_DURATION, HTTP_REQUESTS
from app.core.ratelimit import limiter
from app.core.security import SecurityHeadersMiddleware, hash_password
from app.models.enums import UserRole
from app.models.user import User

log = get_logger("app.main")

API_PREFIX = "/api/v1"


def ensure_bootstrap_admin(settings: Settings) -> bool:
    """Create the first admin if the users table is empty. Returns True if created."""
    with session_scope() as db:
        if db.query(User.id).first() is not None:
            return False
        db.add(
            User(
                username=settings.admin_bootstrap_username.lower(),
                full_name="Bootstrap Admin",
                password_hash=hash_password(settings.admin_bootstrap_password),
                role=UserRole.admin.value,
                must_change_password=settings.is_production,
            )
        )
    log.info("bootstrap_admin_created", username=settings.admin_bootstrap_username)
    return True


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level, "backend")
    if settings.is_production:
        problems = settings.validate_production()
        if problems:
            for p in problems:
                log.error("production_config_error", problem=p)
            raise RuntimeError("Refusing to start in production: " + "; ".join(problems))
    try:
        ensure_bootstrap_admin(settings)
    except Exception as exc:  # noqa: BLE001  (DB not migrated yet: /health will report it)
        log.error("bootstrap_admin_failed", error=str(exc))
    try:
        from app.recognition import get_engine

        get_engine(settings)  # warm up (loads ONNX models / builds HTTP client)
    except Exception as exc:  # noqa: BLE001
        log.warning("engine_warmup_failed", engine=settings.recognition_engine, error=str(exc))
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    docs_on = (not settings.is_production) or settings.enable_docs
    app = FastAPI(
        title="CampusFace API",
        version=settings.app_version,
        description="Consented campus face recognition and movement logging.",
        lifespan=lifespan,
        docs_url="/docs" if docs_on else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs_on else None,
    )
    install_error_handlers(app)

    app.state.limiter = limiter
    app.add_middleware(SlowAPIMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Requested-With", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        request.state.request_id = rid
        bind_request_context(request_id=rid)
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = rid
            return response
        finally:
            route = request.scope.get("route")
            path = getattr(route, "path", None) or "unmatched"  # template, not raw (cardinality)
            HTTP_REQUESTS.labels(request.method, path, str(status)).inc()
            HTTP_DURATION.labels(request.method, path).observe(time.perf_counter() - start)
            clear_request_context("request_id")

    app.include_router(ops.root_router)
    for module in (
        ops,
        auth,
        users,
        audit,
        persons,
        enrollment,
        cameras,
        recognize,
        sightings,
        review,
        snapshots,
        stats,
        internal,
    ):
        app.include_router(module.router, prefix=API_PREFIX)
    return app


app = create_app()
