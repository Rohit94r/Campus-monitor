"""HTTP client for the backend /internal API (service-token auth, retries with backoff)."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

import httpx

from .config import Settings
from .logging import get_logger

log = get_logger("worker.backend")


class BackendError(Exception):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class BackendClientError(BackendError):
    """4xx: not retried."""


class BackendUnavailable(BackendError):
    """5xx / network errors after all retries."""


class BackendClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        client: httpx.Client | None = None,
        retries: int = 3,
        backoff: float = 0.5,
        timeout: float = 15.0,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.base_url = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {token}"}
        self._client = client or httpx.Client(timeout=timeout)
        self.retries = retries
        self.backoff = backoff
        self._sleep = sleep

    @classmethod
    def from_settings(cls, s: Settings, **kw) -> BackendClient:
        return cls(s.backend_url, s.service_token, **kw)

    def close(self) -> None:
        self._client.close()

    def _request(self, method: str, path: str, **kw) -> httpx.Response:
        url = f"{self.base_url}/api/v1{path}"
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                resp = self._client.request(method, url, headers=self._headers, **kw)
            except httpx.TransportError as e:
                last = e
            else:
                if resp.status_code < 400:
                    return resp
                if resp.status_code < 500:
                    raise BackendClientError(
                        f"{method} {path} -> {resp.status_code}", resp.status_code
                    )
                last = BackendError(f"{method} {path} -> {resp.status_code}", resp.status_code)
            if attempt < self.retries:
                delay = self.backoff * (2**attempt)
                log.warning(
                    "backend_retry", path=path, attempt=attempt + 1, delay=delay, error=str(last)
                )
                self._sleep(delay)
        raise BackendUnavailable(f"{method} {path} failed: {last}")

    def get_cameras(self) -> list[dict[str, Any]]:
        data = self._request("GET", "/internal/cameras").json()
        return data["cameras"] if isinstance(data, dict) else data

    def post_crop(self, crop_jpeg: bytes, meta: dict[str, Any]) -> dict[str, Any]:
        resp = self._request(
            "POST",
            "/internal/recognize-crop",
            files={"crop": ("crop.jpg", crop_jpeg, "image/jpeg")},
            data={"meta": json.dumps(meta)},
        )
        return resp.json()

    def post_heartbeat(self, camera_id: str, payload: dict[str, Any]) -> None:
        self._request("POST", f"/internal/cameras/{camera_id}/heartbeat", json=payload)
