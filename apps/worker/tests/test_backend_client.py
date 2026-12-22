import json

import httpx
import pytest
import respx

from worker.backend_client import BackendClient, BackendClientError, BackendUnavailable
from worker.jobs import recognize_crop

BASE = "http://backend:8000"


def mk():
    sleeps = []
    return BackendClient(BASE, "tok", retries=3, backoff=0.1, sleep=sleeps.append), sleeps


@respx.mock
def test_get_cameras_sends_bearer():
    route = respx.get(f"{BASE}/api/v1/internal/cameras").mock(
        return_value=httpx.Response(200, json={"cameras": [{"id": "c1", "rtsp_url": "x"}]})
    )
    c, _ = mk()
    assert c.get_cameras() == [{"id": "c1", "rtsp_url": "x"}]
    assert route.calls[0].request.headers["authorization"] == "Bearer tok"


@respx.mock
def test_retries_on_5xx_then_succeeds():
    route = respx.get(f"{BASE}/api/v1/internal/cameras").mock(
        side_effect=[
            httpx.Response(503),
            httpx.ConnectError("x"),
            httpx.Response(200, json={"cameras": []}),
        ]
    )
    c, sleeps = mk()
    assert c.get_cameras() == []
    assert route.call_count == 3 and sleeps == [0.1, 0.2]


@respx.mock
def test_gives_up_after_retries():
    respx.get(f"{BASE}/api/v1/internal/cameras").mock(return_value=httpx.Response(500))
    c, sleeps = mk()
    with pytest.raises(BackendUnavailable):
        c.get_cameras()
    assert len(sleeps) == 3


@respx.mock
def test_4xx_not_retried():
    route = respx.get(f"{BASE}/api/v1/internal/cameras").mock(return_value=httpx.Response(401))
    c, sleeps = mk()
    with pytest.raises(BackendClientError):
        c.get_cameras()
    assert route.call_count == 1 and sleeps == []


@respx.mock
def test_post_crop_multipart():
    route = respx.post(f"{BASE}/api/v1/internal/recognize-crop").mock(
        return_value=httpx.Response(200, json={"status": "identified"})
    )
    c, _ = mk()
    out = c.post_crop(b"\xff\xd8jpg", {"camera_id": "c1"})
    assert out["status"] == "identified"
    req = route.calls[0].request
    assert req.headers["content-type"].startswith("multipart/form-data")
    body = req.content
    assert b'name="crop"' in body and b'name="meta"' in body and b'"camera_id": "c1"' in body


@respx.mock
def test_heartbeat():
    route = respx.post(f"{BASE}/api/v1/internal/cameras/c1/heartbeat").mock(
        return_value=httpx.Response(204)
    )
    c, _ = mk()
    c.post_heartbeat("c1", {"status": "online"})
    assert json.loads(route.calls[0].request.content) == {"status": "online"}


@respx.mock
def test_job_builds_meta_and_swallows_4xx():
    route = respx.post(f"{BASE}/api/v1/internal/recognize-crop").mock(
        return_value=httpx.Response(422)
    )
    c, _ = mk()
    r = recognize_crop(
        "c1",
        "c1:3",
        (1, 2, 3, 4),
        "2026-01-01T00:00:00+00:00",
        {"blur": 1, "face_size": 90, "det_score": 0.9},
        b"jpg",
        (640, 480),
        client=c,
    )
    assert r is None
    meta = json.loads(
        route.calls[0]
        .request.content.split(b'name="meta"')[1]
        .split(b"\r\n\r\n")[1]
        .split(b"\r\n--")[0]
    )
    assert meta["bbox"] == {"x": 1, "y": 2, "w": 3, "h": 4}
    assert meta["source"] == "cctv_rtsp" and meta["track_id"] == "c1:3"


@respx.mock
def test_job_raises_on_5xx_for_rq_failure():
    respx.post(f"{BASE}/api/v1/internal/recognize-crop").mock(return_value=httpx.Response(502))
    c, _ = mk()
    with pytest.raises(BackendUnavailable):
        recognize_crop("c1", "t", (0, 0, 1, 1), "x", {}, b"j", client=c)
