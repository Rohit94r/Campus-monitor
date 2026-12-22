"""Application settings (pydantic-settings). Every env var from docs/contracts.md section 2.

Field names are the lower-case env var names. Use `get_settings()` (cached); tests call
`get_settings.cache_clear()` after changing the environment.
"""

from __future__ import annotations

import os
from functools import lru_cache
from urllib.parse import quote_plus

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Local (non-docker) runs read the repo-root .env; tests set CF_ENV_FILE="" to disable.
_ENV_FILE = os.environ.get("CF_ENV_FILE", "../../.env") or None

# engine name -> suffix of per-engine threshold overrides
_ENGINE_SUFFIX = {"opencv_sface": "sface", "sface": "sface", "compreface": "compreface"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore", case_sensitive=False)

    # --- general
    env: str = "development"  # development|production
    domain: str = "localhost"
    tz: str = "UTC"
    log_level: str = "INFO"
    enable_docs: bool = False
    # Consented-use guard: persons/enrollment require recorded consent (set false only for legacy data)
    require_consent: bool = True
    college_name: str = "Demo College"
    college_logo_url: str = ""
    app_version: str = "0.1.0"

    # --- database
    postgres_user: str = "campusface"
    postgres_password: str = "CHANGE_ME_POSTGRES"
    postgres_db: str = "campusface"
    postgres_host: str = "postgres"
    postgres_port: int = 5432
    database_url: str = ""  # derived from POSTGRES_* when empty
    db_pool_size: int = 10

    # --- redis
    redis_password: str = "CHANGE_ME_REDIS"
    redis_url: str = ""  # derived when empty
    redis_host: str = "redis"
    redis_port: int = 6379

    # --- storage
    storage_backend: str = "minio"  # minio|local
    storage_fallback_local: bool = False
    minio_endpoint: str = "minio:9000"
    minio_access_key: str = "campusface"
    minio_secret_key: str = "CHANGE_ME_MINIO"
    minio_bucket: str = "campusface"
    minio_secure: bool = False
    local_storage_dir: str = "/data/storage"
    store_full_frame: bool = False
    store_raw_images: bool = False

    # --- auth / security
    jwt_secret: str = "CHANGE_ME_JWT"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    cookie_secure: bool = False
    cookie_name: str = "cf_access"
    cookie_samesite: str = "lax"
    service_token: str = "CHANGE_ME_SERVICE_TOKEN"
    admin_bootstrap_username: str = "admin"
    admin_bootstrap_password: str = "CHANGE_ME_ADMIN"
    cors_origins: str = "http://localhost:3000,http://localhost:8080"
    rate_limit_login: str = "5/minute"
    rate_limit_recognize: str = "30/minute"
    rate_limit_default: str = "300/minute"
    rate_limit_enabled: bool = True
    rate_limit_storage_uri: str = ""  # empty -> redis_url; tests use memory://
    max_upload_mb: int = 8
    allowed_image_types: str = "image/jpeg,image/png"
    trusted_proxy_hops: int = 1
    metrics_token: str = ""  # bearer for /metrics (REQUIRED when ENV=production)
    enforce_password_change: bool = True  # block API use while must_change_password is set
    enrollment_root: str = "/enrollment"  # allowlisted root for server-side bulk import
    mock_video_root: str = "/data/mock-videos"  # allowed root for file:// camera sources

    # --- recognition
    recognition_engine: str = "opencv_sface"  # compreface|opencv_sface
    match_threshold: float = 0.80
    unknown_threshold: float = 0.60
    match_threshold_sface: float | None = None
    unknown_threshold_sface: float | None = None
    match_threshold_compreface: float | None = None
    unknown_threshold_compreface: float | None = None
    min_face_size: int = 80
    min_face_size_mobile: int = 60
    blur_threshold: float = 60.0
    frame_sample_rate: float = 2
    top_k: int = 3
    dedup_window_seconds: int = 30
    track_recognize_interval_seconds: int = 10
    track_max_age_seconds: float = 3
    track_iou_threshold: float = 0.3
    track_quality_window_frames: int = 5
    sface_cosine_anchor: float = 0.363
    compreface_sim_anchor: float = 0.80
    models_dir: str = "/models"
    sface_model_path: str = "/models/face_recognition_sface_2021dec.onnx"
    yunet_model_path: str = "/models/face_detection_yunet_2023mar.onnx"
    yunet_score_threshold: float = 0.8
    compreface_url: str = "http://compreface-api:8080"
    compreface_recognition_api_key: str = ""
    compreface_detection_api_key: str = ""
    compreface_timeout_seconds: float = 10
    compreface_det_prob_threshold: float = 0.8
    compreface_face_plugins: str = ""
    compreface_postgres_password: str = "CHANGE_ME_CFDB"

    # --- worker (backend only needs the heartbeat staleness view)
    worker_heartbeat_seconds: int = 15

    # --- retention (days; 0 = keep forever)
    retention_snapshots_days: int = 30
    retention_raw_events_days: int = 14
    retention_audit_days: int = 365
    retention_sightings_days: int = 180
    retention_run_hour_utc: int = 3

    # ------------------------------------------------------------------ derived
    @model_validator(mode="after")
    def _derive_and_check(self) -> Settings:
        if not self.database_url:
            self.database_url = (
                f"postgresql+psycopg://{quote_plus(self.postgres_user)}:"
                f"{quote_plus(self.postgres_password)}@{self.postgres_host}:"
                f"{self.postgres_port}/{self.postgres_db}"
            )
        if not self.redis_url:
            self.redis_url = (
                f"redis://:{quote_plus(self.redis_password)}@{self.redis_host}:{self.redis_port}/0"
            )
        for eng in ("opencv_sface", "compreface"):
            match, unknown = self.thresholds_for(eng)
            if not (0 < unknown <= match <= 1):
                raise ValueError(
                    f"threshold invariant 0 < UNKNOWN <= MATCH <= 1 violated for {eng}: "
                    f"unknown={unknown} match={match}"
                )
        return self

    # ------------------------------------------------------------------ helpers
    @property
    def is_production(self) -> bool:
        return self.env.lower() == "production"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def allowed_image_types_list(self) -> list[str]:
        return [t.strip().lower() for t in self.allowed_image_types.split(",") if t.strip()]

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    def thresholds_for(self, engine_name: str) -> tuple[float, float]:
        """Return (match, unknown) for an engine, honouring MATCH_/UNKNOWN_THRESHOLD_<ENGINE>."""
        suffix = _ENGINE_SUFFIX.get(engine_name)
        match, unknown = self.match_threshold, self.unknown_threshold
        if suffix:
            match = getattr(self, f"match_threshold_{suffix}") or match
            unknown = getattr(self, f"unknown_threshold_{suffix}") or unknown
        return match, unknown

    def validate_production(self) -> list[str]:
        """Return a list of problems that must stop startup when ENV=production."""
        problems: list[str] = []
        secrets = {
            "JWT_SECRET": self.jwt_secret,
            "SERVICE_TOKEN": self.service_token,
            "POSTGRES_PASSWORD": self.postgres_password,
            "REDIS_PASSWORD": self.redis_password,
            "MINIO_SECRET_KEY": self.minio_secret_key,
            "ADMIN_BOOTSTRAP_PASSWORD": self.admin_bootstrap_password,
        }
        if self.recognition_engine == "compreface":
            secrets["COMPREFACE_POSTGRES_PASSWORD"] = self.compreface_postgres_password
        for name, value in secrets.items():
            if not value or value.startswith("CHANGE_ME"):
                problems.append(f"{name} is unset or still a CHANGE_ME placeholder")
        if len(self.jwt_secret) < 32:
            problems.append("JWT_SECRET must be at least 32 characters")
        if "*" in self.cors_origins_list:
            problems.append("CORS_ORIGINS must not contain '*' in production")
        if not self.cookie_secure:
            problems.append("COOKIE_SECURE must be true in production")
        if not self.metrics_token or self.metrics_token.startswith("CHANGE_ME"):
            problems.append("METRICS_TOKEN must be set in production (/metrics bearer token)")
        return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()
