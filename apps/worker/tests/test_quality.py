import numpy as np

from worker.quality import QualityParams, assess, blur_score, yaw_proxy

P = QualityParams(min_face_size=80, blur_threshold=60.0, max_yaw_proxy=0.45)
FRONT = np.array([[40, 50], [80, 50], [60, 70], [45, 90], [75, 90]], dtype=float)


def sharp(n=160):
    rng = np.random.default_rng(0)
    return rng.integers(0, 255, (n, n, 3), dtype=np.uint8)


def flat(n=160):
    return np.full((n, n, 3), 128, dtype=np.uint8)


def test_blur_score_sharp_vs_flat():
    assert blur_score(sharp()) > 1000
    assert blur_score(flat()) < 1e-6
    assert blur_score(np.zeros((0, 0, 3), np.uint8)) == 0.0


def test_ok_face():
    r = assess(sharp(), 160, 160, 0.95, FRONT, P)
    assert r.ok and r.reason is None and 0.5 < r.score <= 0.95


def test_too_small():
    r = assess(sharp(), 60, 120, 0.95, FRONT, P)
    assert not r.ok and r.reason == "too_small" and r.face_size == 60


def test_blurry():
    r = assess(flat(), 160, 160, 0.95, FRONT, P)
    assert r.reason == "blurry"


def test_non_frontal():
    side = FRONT.copy()
    side[2] = [80, 70]  # nose shifted toward one eye
    assert yaw_proxy(side) > 0.45
    r = assess(sharp(), 160, 160, 0.95, side, P)
    assert r.reason == "non_frontal"


def test_score_monotonic_in_size():
    a = assess(sharp(), 100, 100, 0.9, FRONT, P).score
    b = assess(sharp(), 200, 200, 0.9, FRONT, P).score
    assert b > a
