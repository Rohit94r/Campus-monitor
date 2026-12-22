"""Ops endpoints (bootstrap-owned): /health, /health/ready, /metrics, /api/v1/config/public."""

from __future__ import annotations

import hmac

import redis as redis_lib
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.deps import get_db, get_redis
from app.core.errors import APIError

root_router = APIRouter(tags=["ops"])  # mounted at /
router = APIRouter(tags=["ops"])  # mounted at /api/v1


def _check_db(db: Session) -> str:
    try:
        db.execute(text("SELECT 1"))
        return "ok"
    except Exception as exc:  # noqa: BLE001
        return f"error: {type(exc).__name__}"


def _check_redis(r: redis_lib.Redis) -> str:
    try:
        r.ping()
        return "ok"
    except Exception as exc:  # noqa: BLE001
        return f"error: {type(exc).__name__}"


def _check_storage(settings: Settings) -> str:
    try:
        from app.services.storage import get_storage  # owned by backend-recognition
    except ImportError:
        return "unconfigured"
    try:
        get_storage(settings).exists("healthcheck/none")
        return "ok"
    except Exception as exc:  # noqa: BLE001
        return f"error: {type(exc).__name__}"


def _check_engine(settings: Settings) -> dict:
    try:
        from app.recognition import get_engine

        h = get_engine(settings).health()
        name = h.get("engine", settings.recognition_engine)
        from app.core.metrics import ENGINE_UP

        ENGINE_UP.labels(name).set(1 if h.get("ok") else 0)
        return {"name": name, "ok": bool(h.get("ok"))}
    except Exception:  # noqa: BLE001  (engine not built yet / model missing / CompreFace down)
        return {"name": settings.recognition_engine, "ok": False}


@root_router.get("/health")
def health(db: Session = Depends(get_db), r: redis_lib.Redis = Depends(get_redis)):
    settings = get_settings()
    checks = {
        "db": _check_db(db),
        "redis": _check_redis(r),
        "storage": _check_storage(settings),
        "engine": _check_engine(settings),
    }
    ok_all = (
        checks["db"] == "ok"
        and checks["redis"] == "ok"
        and checks["storage"] in ("ok", "unconfigured")
        and checks["engine"]["ok"]
    )
    body = {
        "status": "ok" if ok_all else "degraded",
        "checks": checks,
        "version": settings.app_version,
    }
    # 503 only when the DB is down; engine/redis/storage problems report "degraded".
    return JSONResponse(body, status_code=200 if checks["db"] == "ok" else 503)


@root_router.get("/health/ready")
def ready(db: Session = Depends(get_db), r: redis_lib.Redis = Depends(get_redis)):
    checks = {"db": _check_db(db), "redis": _check_redis(r)}
    ok = all(v == "ok" for v in checks.values())
    return JSONResponse(
        {"status": "ok" if ok else "unavailable", "checks": checks}, 200 if ok else 503
    )


@root_router.get("/metrics", include_in_schema=False)
def metrics(request: Request):
    """Prometheus scrape. Not routed by Caddy; optional METRICS_TOKEN bearer."""
    token = get_settings().metrics_token
    if token:
        auth = request.headers.get("authorization", "")
        supplied = auth[7:] if auth.lower().startswith("bearer ") else ""
        if not hmac.compare_digest(supplied.encode(), token.encode()):
            raise APIError(401, "UNAUTHENTICATED", "Invalid metrics token")
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@router.get("/config/public")
def public_config():
    s = get_settings()
    match, unknown = s.thresholds_for(s.recognition_engine)
    return {
        "college_name": s.college_name,
        "logo_url": s.college_logo_url or None,
        "match_threshold": match,
        "unknown_threshold": unknown,
        "engine": s.recognition_engine,
    }
