"""Object storage for snapshots / enrollment images (docs/contracts.md s7).

MinIO via boto3 (generic S3, so the store is swappable) with a local-disk implementation used by
unit tests, and as a fallback when `STORAGE_FALLBACK_LOCAL=true` and MinIO is unreachable at
startup. The bucket is private; bytes are only served through auth-checked API endpoints.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

log = get_logger(__name__)


class StorageError(Exception):
    pass


class Storage(Protocol):
    def put(self, key: str, data: bytes, content_type: str = "image/jpeg") -> str: ...
    def get(self, key: str) -> bytes: ...
    def stream(self, key: str) -> Iterator[bytes]: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...
    def delete_prefix(self, prefix: str) -> int: ...
    def list_older_than(self, prefix: str, cutoff: datetime) -> Iterator[str]: ...


# ---------------------------------------------------------------- key helpers


def _day_path(ts: datetime) -> str:
    ts = ts.astimezone(UTC)
    return f"{ts:%Y}/{ts:%m}/{ts:%d}"


def snapshot_key(sighting_id, ts: datetime) -> str:
    return f"snapshots/{_day_path(ts)}/{sighting_id}.jpg"


def frame_key(sighting_id, ts: datetime) -> str:
    return f"frames/{_day_path(ts)}/{sighting_id}.jpg"


def raw_key(event_id, ts: datetime) -> str:
    return f"raw/{_day_path(ts)}/{event_id}.jpg"


def enrollment_key(person_id, image_id) -> str:
    return f"enrollment/{person_id}/{image_id}.jpg"


# ---------------------------------------------------------------- local disk


class LocalStorage:
    def __init__(self, root: str):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root != p and self.root not in p.parents:
            raise StorageError("invalid storage key")
        return p

    def put(self, key: str, data: bytes, content_type: str = "image/jpeg") -> str:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(p)
        return key

    def get(self, key: str) -> bytes:
        p = self._path(key)
        if not p.is_file():
            raise FileNotFoundError(key)
        return p.read_bytes()

    def stream(self, key: str) -> Iterator[bytes]:
        p = self._path(key)
        if not p.is_file():
            raise FileNotFoundError(key)
        with p.open("rb") as fh:
            while chunk := fh.read(64 * 1024):
                yield chunk

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def delete_prefix(self, prefix: str) -> int:
        n = 0
        base = self._path(prefix.rstrip("/"))
        if base.is_file():
            base.unlink()
            return 1
        if not base.is_dir():
            return 0
        for f in list(base.rglob("*")):
            if f.is_file():
                f.unlink()
                n += 1
        return n

    def list_older_than(self, prefix: str, cutoff: datetime) -> Iterator[str]:
        base = self._path(prefix.rstrip("/"))
        if not base.is_dir():
            return
        ts = cutoff.timestamp()
        for f in base.rglob("*"):
            if f.is_file() and f.stat().st_mtime < ts:
                yield f.relative_to(self.root).as_posix()


# ---------------------------------------------------------------- MinIO / S3


class MinioStorage:
    def __init__(self, settings: Settings):
        import boto3
        from botocore.config import Config

        scheme = "https" if settings.minio_secure else "http"
        endpoint = settings.minio_endpoint
        if not endpoint.startswith(("http://", "https://")):
            endpoint = f"{scheme}://{endpoint}"
        self.bucket = settings.minio_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=settings.minio_access_key,
            aws_secret_access_key=settings.minio_secret_key,
            region_name="us-east-1",
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=3,
                read_timeout=10,
                retries={"max_attempts": 2},
            ),
        )

    def ensure_bucket(self) -> None:
        from botocore.exceptions import ClientError

        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in ("404", "NoSuchBucket", "NotFound"):
                self.client.create_bucket(Bucket=self.bucket)  # private by default
            else:
                raise

    def put(self, key: str, data: bytes, content_type: str = "image/jpeg") -> str:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)
        return key

    def get(self, key: str) -> bytes:
        from botocore.exceptions import ClientError

        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except ClientError as exc:
            if _is_missing(exc):
                raise FileNotFoundError(key) from exc
            raise

    def stream(self, key: str) -> Iterator[bytes]:
        from botocore.exceptions import ClientError

        try:
            body = self.client.get_object(Bucket=self.bucket, Key=key)["Body"]
        except ClientError as exc:
            if _is_missing(exc):
                raise FileNotFoundError(key) from exc
            raise
        try:
            yield from body.iter_chunks(64 * 1024)
        finally:
            body.close()

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError as exc:
            if _is_missing(exc):
                return False
            raise

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)  # S3 delete is idempotent

    def _iter_objects(self, prefix: str):
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            yield from page.get("Contents", [])

    def delete_prefix(self, prefix: str) -> int:
        keys = [o["Key"] for o in self._iter_objects(prefix)]
        for i in range(0, len(keys), 1000):
            batch = keys[i : i + 1000]
            self.client.delete_objects(
                Bucket=self.bucket, Delete={"Objects": [{"Key": k} for k in batch], "Quiet": True}
            )
        return len(keys)

    def list_older_than(self, prefix: str, cutoff: datetime) -> Iterator[str]:
        for obj in self._iter_objects(prefix):
            if obj["LastModified"] < cutoff:
                yield obj["Key"]


def _is_missing(exc) -> bool:
    code = str(exc.response.get("Error", {}).get("Code", ""))
    return code in ("404", "NoSuchKey", "NotFound")


# ---------------------------------------------------------------- factory

_lock = threading.Lock()
_cache: dict[tuple, Storage] = {}


def get_storage(settings: Settings | None = None) -> Storage:
    settings = settings or get_settings()
    key = (
        settings.storage_backend,
        settings.minio_endpoint,
        settings.minio_bucket,
        settings.local_storage_dir,
    )
    with _lock:
        st = _cache.get(key)
        if st is not None:
            return st
        if settings.storage_backend == "local":
            st = LocalStorage(settings.local_storage_dir)
        else:
            try:
                m = MinioStorage(settings)
                m.ensure_bucket()
                st = m
            except Exception as exc:
                if settings.storage_fallback_local:
                    log.warning("minio_unreachable_using_local", error=str(exc))
                    st = LocalStorage(settings.local_storage_dir)
                else:
                    # Do not cache: allow recovery once MinIO is back. /health reports it.
                    raise StorageError(f"object storage unavailable: {exc}") from exc
        _cache[key] = st
        return st


def reset_storage() -> None:
    with _lock:
        _cache.clear()
