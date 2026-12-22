"""Engine tests: calibration, CompreFace client (respx mocks), SFace index + real SFace engine."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import cv2
import httpx
import numpy as np
import pytest
import respx

from app.core.config import Settings
from app.recognition.base import (
    CONF_ANCHOR,
    EngineError,
    MultipleFacesError,
    NoFaceError,
    calibrate,
)
from app.recognition.compreface_engine import CompreFaceEngine
from app.recognition.sface_index import SFaceIndex, embedding_to_bytes, normalize
from tests.fakes import noisy_jpeg

# ---------------------------------------------------------------- calibrate


def test_calibrate_anchor_points():
    assert calibrate(0.0, 0.363) == 0.0 and calibrate(-1, 0.363) == 0.0
    assert calibrate(1.0, 0.363) == 1.0 and calibrate(5, 0.363) == 1.0
    assert calibrate(0.363, 0.363) == pytest.approx(CONF_ANCHOR)
    assert calibrate(0.272, 0.363) == pytest.approx(0.60, abs=0.01)  # default UNKNOWN threshold
    assert calibrate(0.5, 0.363) == pytest.approx(0.8 + 0.2 * (0.5 - 0.363) / (1 - 0.363))
    assert calibrate(0.8, 0.8) == pytest.approx(0.8)  # identity anchor (CompreFace default)
    xs = [i / 100 for i in range(101)]
    ys = [calibrate(x, 0.363) for x in xs]
    assert ys == sorted(ys)  # monotonic


# ---------------------------------------------------------------- CompreFace (respx)

URL = "http://cf.test:8080"


@pytest.fixture
def cf():
    s = Settings(
        compreface_url=URL,
        compreface_recognition_api_key="KEY",
        compreface_detection_api_key="",
        _env_file=None,
    )
    return CompreFaceEngine(s, backoff=0)


@respx.mock
def test_cf_enroll_creates_subject_then_adds_face(cf):
    subj = respx.post(f"{URL}/api/v1/recognition/subjects").respond(200, json={"subject": "S1"})
    face = respx.post(f"{URL}/api/v1/recognition/faces").respond(
        201,
        json={"image_id": "img-123", "subject": "S1"},  # real CompreFace answers 201
    )
    assert cf.enroll_face("S1", noisy_jpeg()) == "img-123"
    assert subj.calls.last.request.headers["x-api-key"] == "KEY"
    q = face.calls.last.request.url.params
    assert q["subject"] == "S1" and float(q["det_prob_threshold"]) == 0.8
    assert b"filename=" in face.calls.last.request.content


@respx.mock
def test_cf_enroll_ignores_existing_subject(cf):
    respx.post(f"{URL}/api/v1/recognition/subjects").respond(
        400, json={"message": "Subject already exists"}
    )
    respx.post(f"{URL}/api/v1/recognition/faces").respond(200, json={"image_id": "i2"})
    assert cf.enroll_face("S1", noisy_jpeg()) == "i2"


@respx.mock
def test_cf_enroll_no_face_and_multiple_faces(cf):
    respx.post(f"{URL}/api/v1/recognition/subjects").respond(200, json={})
    route = respx.post(f"{URL}/api/v1/recognition/faces")
    route.respond(400, json={"message": "No face is found in the given image", "code": 28})
    with pytest.raises(NoFaceError):
        cf.enroll_face("S1", noisy_jpeg())
    route.respond(400, json={"message": "There is more than one face in the given image"})
    with pytest.raises(MultipleFacesError):
        cf.enroll_face("S1", noisy_jpeg())


@respx.mock
def test_cf_retries_5xx_then_succeeds(cf):
    respx.post(f"{URL}/api/v1/recognition/subjects").respond(200, json={})
    route = respx.post(f"{URL}/api/v1/recognition/faces").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json={"image_id": "ok"})]
    )
    assert cf.enroll_face("S1", noisy_jpeg()) == "ok"
    assert route.call_count == 2


@respx.mock
def test_cf_gives_up_after_retries(cf):
    route = respx.post(f"{URL}/api/v1/recognition/subjects").respond(500)
    with pytest.raises(EngineError):
        cf.enroll_face("S1", noisy_jpeg())
    assert route.call_count == 3  # 1 try + 2 retries


@respx.mock
def test_cf_timeout_is_engine_error(cf):
    respx.post(f"{URL}/api/v1/recognition/subjects").mock(side_effect=httpx.ConnectTimeout("t"))
    with pytest.raises(EngineError):
        cf.enroll_face("S1", noisy_jpeg())


def test_cf_missing_api_key():
    eng = CompreFaceEngine(Settings(compreface_url=URL, _env_file=None), backoff=0)
    with pytest.raises(EngineError, match="API_KEY"):
        eng.identify(noisy_jpeg())
    assert eng.health()["ok"] is False


RECOGNIZE = {
    "result": [
        {
            "box": {"probability": 0.99, "x_min": 10, "y_min": 20, "x_max": 60, "y_max": 90},
            "subjects": [
                {"subject": "S2", "similarity": 0.55},
                {"subject": "S1", "similarity": 0.93},
            ],
        },
        {
            "box": {"probability": 0.97, "x_min": 100, "y_min": 100, "x_max": 300, "y_max": 330},
            "subjects": [{"subject": "S3", "similarity": 0.85}],
        },
    ]
}


@respx.mock
def test_cf_identify_maps_boxes_similarity_and_sorts_faces(cf):
    route = respx.post(f"{URL}/api/v1/recognition/recognize").respond(200, json=RECOGNIZE)
    out = cf.identify(noisy_jpeg(), top_k=3)
    q = route.calls.last.request.url.params
    assert q["prediction_count"] == "3" and q["limit"] == "0"
    # largest face first
    (f0, c0), (f1, c1) = out
    assert (f0.bbox.x, f0.bbox.y, f0.bbox.w, f0.bbox.h) == (100, 100, 200, 230)
    assert c0[0].subject_key == "S3" and c0[0].confidence == pytest.approx(0.85)
    assert (f1.bbox.w, f1.bbox.h) == (50, 70)
    assert [c.subject_key for c in c1] == ["S1", "S2"]  # sorted by confidence
    assert c1[0].native_score == 0.93 and c1[0].confidence == pytest.approx(0.93)


@respx.mock
def test_cf_similarity_anchor_calibration():
    s = Settings(
        compreface_url=URL,
        compreface_recognition_api_key="K",
        compreface_sim_anchor=0.7,
        _env_file=None,
    )
    eng = CompreFaceEngine(s, backoff=0)
    respx.post(f"{URL}/api/v1/recognition/recognize").respond(
        200,
        json={
            "result": [
                {
                    "box": {"x_min": 0, "y_min": 0, "x_max": 80, "y_max": 80},
                    "subjects": [{"subject": "S1", "similarity": 0.7}],
                }
            ]
        },
    )
    assert eng.identify(noisy_jpeg())[0][1][0].confidence == pytest.approx(0.80)


@respx.mock
def test_cf_identify_no_face_returns_empty(cf):
    respx.post(f"{URL}/api/v1/recognition/recognize").respond(
        400, json={"message": "No face is found in the given image"}
    )
    assert cf.identify(noisy_jpeg()) == []


@respx.mock
def test_cf_identify_other_errors_raise(cf):
    respx.post(f"{URL}/api/v1/recognition/recognize").respond(401, json={"message": "bad key"})
    with pytest.raises(EngineError):
        cf.identify(noisy_jpeg())


@respx.mock
def test_cf_oversized_image_is_downscaled_and_boxes_scaled_back(cf):
    big = np.random.default_rng(1).integers(0, 255, (3000, 4000, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".png", big)  # png of noise is > 4.5 MB
    assert len(buf) > 4_500_000
    route = respx.post(f"{URL}/api/v1/recognition/recognize").respond(
        200,
        json={
            "result": [
                {
                    "box": {"x_min": 96, "y_min": 96, "x_max": 192, "y_max": 192},
                    "subjects": [],
                }
            ]
        },
    )
    face, _ = cf.identify(buf.tobytes())[0]
    sent = route.calls.last.request.content
    assert len(sent) < 5_000_000
    scale = 1920 / 4000
    assert face.bbox.x == round(96 / scale)  # mapped back to original coordinates
    assert face.bbox.w == round(192 / scale) - round(96 / scale)


@respx.mock
def test_cf_delete_is_idempotent(cf):
    respx.delete(f"{URL}/api/v1/recognition/faces/abc").respond(404)
    respx.delete(f"{URL}/api/v1/recognition/subjects/S1").respond(200, json={})
    cf.delete_face("abc")
    cf.delete_subject("S1")
    respx.delete(f"{URL}/api/v1/recognition/subjects/S2").respond(500)
    with pytest.raises(EngineError):
        cf.delete_subject("S2")


@respx.mock
def test_cf_health(cf):
    route = respx.get(f"{URL}/api/v1/recognition/subjects").respond(200, json={"subjects": []})
    assert cf.health()["ok"] is True
    route.respond(401)
    h = cf.health()
    assert h["ok"] is False and "401" in h["detail"]
    route.mock(side_effect=httpx.ConnectError("refused"))
    assert cf.health()["ok"] is False


@respx.mock
def test_cf_detect_uses_detection_service_when_key_set():
    s = Settings(
        compreface_url=URL,
        compreface_recognition_api_key="R",
        compreface_detection_api_key="D",
        _env_file=None,
    )
    eng = CompreFaceEngine(s, backoff=0)
    route = respx.post(f"{URL}/api/v1/detection/detect").respond(
        200,
        json={
            "result": [
                {"box": {"probability": 0.9, "x_min": 1, "y_min": 2, "x_max": 11, "y_max": 22}}
            ]
        },
    )
    faces = eng.detect(noisy_jpeg())
    assert route.calls.last.request.headers["x-api-key"] == "D"
    assert (faces[0].bbox.w, faces[0].bbox.h) == (10, 20)


# ---------------------------------------------------------------- SFace index


def vec(seed: int) -> np.ndarray:
    return normalize(np.random.default_rng(seed).normal(size=128))


def test_index_search_best_per_subject_and_top_k():
    rows = [
        ("f1", "A", embedding_to_bytes(vec(1))),
        ("f2", "A", embedding_to_bytes(vec(2))),
        ("f3", "B", embedding_to_bytes(vec(3))),
        ("f4", "C", embedding_to_bytes(vec(4))),
    ]
    idx = SFaceIndex(lambda: rows)
    res = idx.search(vec(2) * 7.0, top_k=2)  # query need not be normalised
    assert [c for c, _ in res][0] == "A" and res[0][1] == pytest.approx(1.0, abs=1e-5)
    assert len(res) == 2 and res[0][1] >= res[1][1]
    assert len({c for c, _ in idx.search(vec(1), 10)}) == 3  # one entry per subject


def test_index_empty():
    assert SFaceIndex(lambda: []).search(vec(1)) == []


def test_index_reloads_on_version_change():
    state = {"rows": [("f1", "A", embedding_to_bytes(vec(1)))], "ver": "1", "loads": 0}

    def loader():
        state["loads"] += 1
        return list(state["rows"])

    idx = SFaceIndex(loader, lambda: state["ver"], check_interval=0)
    assert [c for c, _ in idx.search(vec(1))] == ["A"]
    idx.search(vec(1))
    assert state["loads"] == 1  # unchanged version: no reload
    state["rows"].append(("f2", "B", embedding_to_bytes(vec(2))))
    state["ver"] = "2"
    assert {c for c, _ in idx.search(vec(2), 5)} == {"A", "B"}
    assert state["loads"] == 2


def test_index_survives_version_source_failure():
    def boom():
        raise ConnectionError("redis down")

    idx = SFaceIndex(lambda: [("f1", "A", embedding_to_bytes(vec(1)))], boom, check_interval=0)
    assert idx.search(vec(1))[0][0] == "A"


# ---------------------------------------------------------------- real SFace engine (skips)

REPO = Path(__file__).resolve().parents[3]
MODEL_DIRS = [REPO / "models", Path.home() / ".cache/campusface/models"]
IMG_CACHE = Path.home() / ".cache/campusface/test-images"
YUNET, SFACE = "face_detection_yunet_2023mar.onnx", "face_recognition_sface_2021dec.onnx"


def _model_dir() -> Path | None:
    for d in MODEL_DIRS:
        if (d / YUNET).is_file() and (d / SFACE).is_file():
            from app.recognition.models_fetch import MODELS, _valid

            if all(_valid(d / n, MODELS[n][1], MODELS[n][2]) for n in (YUNET, SFACE)):
                return d
    return None


def _face_image() -> bytes | None:
    """Face test image: $CF_TEST_FACE_IMAGE or a cached copy of OpenCV's lena.jpg (never in git)."""
    env = os.environ.get("CF_TEST_FACE_IMAGE")
    for p in ([Path(env)] if env else []) + [IMG_CACHE / "lena.jpg"]:
        if p.is_file():
            return p.read_bytes()
    try:
        r = httpx.get(
            "https://raw.githubusercontent.com/opencv/opencv/4.x/samples/data/lena.jpg",
            timeout=15,
            follow_redirects=True,
        )
        r.raise_for_status()
        IMG_CACHE.mkdir(parents=True, exist_ok=True)
        (IMG_CACHE / "lena.jpg").write_bytes(r.content)
        return r.content
    except Exception:
        return None


@pytest.fixture
def sface(db, monkeypatch):
    d = _model_dir()
    if d is None:
        pytest.skip("SFace/YuNet models not present (run scripts/ops/fetch_models.sh)")
    img = _face_image()
    if img is None:
        pytest.skip("no face test image available offline (set CF_TEST_FACE_IMAGE)")
    from app.recognition.sface_engine import SFaceEngine

    s = Settings(
        models_dir=str(d),
        sface_model_path=str(d / SFACE),
        yunet_model_path=str(d / YUNET),
        _env_file=None,
    )
    import fakeredis

    eng = SFaceEngine(s, redis_getter=lambda: fakeredis.FakeRedis())
    eng.test_image = img
    return eng


def _variant(img_bytes: bytes) -> bytes:
    """Same person, different capture: rescale + brightness shift + mild blur-free recompress."""
    img = cv2.imdecode(np.frombuffer(img_bytes, np.uint8), cv2.IMREAD_COLOR)
    img = cv2.resize(img, None, fx=0.8, fy=0.8)
    img = cv2.convertScaleAbs(img, alpha=1.0, beta=18)
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()


def test_sface_enroll_identify_delete(sface, make_person, db):
    from app.models import FaceEmbedding

    p = make_person(code="LENA1", name="Test Subject")
    faces = sface.detect(sface.test_image)
    assert len(faces) >= 1 and faces[0].bbox.w > 40 and len(faces[0].landmarks) == 5

    assert sface.identify(sface.test_image) == [] or all(
        not c for _, c in sface.identify(sface.test_image)
    )
    face_id = sface.enroll_face("LENA1", sface.test_image)
    uuid.UUID(face_id)
    emb = db.query(FaceEmbedding).one()
    assert emb.person_id == p.id and len(emb.embedding) == 512 and emb.model == "sface_2021dec"

    out = sface.identify(_variant(sface.test_image), top_k=3)
    face, cands = out[0]
    assert cands and cands[0].subject_key == "LENA1"
    assert cands[0].confidence >= 0.80 and 0.3 < cands[0].native_score <= 1.0

    # a different face/scene must not be a confident match for the enrolled subject
    rng = np.random.default_rng(0)
    other = cv2.imencode(".jpg", rng.integers(0, 255, (300, 300, 3), dtype=np.uint8))[1].tobytes()
    assert sface.identify(other) == []

    sface.delete_face(face_id)
    sface.delete_face(face_id)  # idempotent
    assert all(not c for _, c in sface.identify(sface.test_image))
    assert db.query(FaceEmbedding).count() == 0


def test_sface_enroll_errors_and_subject_delete(sface, make_person, db):
    make_person(code="LENA2")
    with pytest.raises(NoFaceError):
        sface.enroll_face("LENA2", noisy_jpeg())
    with pytest.raises(EngineError, match="unknown subject"):
        sface.enroll_face("NOPE", sface.test_image)
    sface.enroll_face("LENA2", sface.test_image)
    sface.enroll_face("LENA2", _variant(sface.test_image))
    sface.delete_subject("LENA2")
    sface.delete_subject("LENA2")
    assert sface.identify(sface.test_image) == [] or not sface.identify(sface.test_image)[0][1]
    assert sface.health()["ok"] is True


def test_sface_enroll_rejects_two_equal_faces(sface, make_person):
    make_person(code="TWO")
    img = cv2.imdecode(np.frombuffer(sface.test_image, np.uint8), cv2.IMREAD_COLOR)
    both = np.hstack([img, img])
    data = cv2.imencode(".jpg", both)[1].tobytes()
    with pytest.raises(MultipleFacesError):
        sface.enroll_face("TWO", data)


def test_sface_precropped_small_face(sface, make_person):
    """Worker crops are small tight crops; the pad-and-redetect fallback must cope."""
    make_person(code="CROP")
    sface.enroll_face("CROP", sface.test_image)
    face = sface.detect(sface.test_image)[0].bbox
    img = cv2.imdecode(np.frombuffer(sface.test_image, np.uint8), cv2.IMREAD_COLOR)
    m = int(face.w * 0.25)
    crop = img[max(0, face.y - m) : face.y + face.h + m, max(0, face.x - m) : face.x + face.w + m]
    data = cv2.imencode(".jpg", crop)[1].tobytes()
    out = sface.identify(data)
    assert out and out[0][1] and out[0][1][0].subject_key == "CROP"
