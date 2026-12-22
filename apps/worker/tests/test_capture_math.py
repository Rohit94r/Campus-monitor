from worker.capture import Backoff, SampleClock, is_file_source, normalize_source, redact


def test_sampling_rate_over_30fps_stream():
    c = SampleClock(2.0)
    n = sum(c.due(i / 30) for i in range(30 * 10))  # 10 s of 30 fps
    assert n == 20 or n == 21


def test_sampling_no_burst_after_stall():
    c = SampleClock(2.0)
    assert c.due(0.0)
    assert c.due(5.0)  # stall
    assert not c.due(5.1)  # no catch-up burst
    assert c.due(5.5)


def test_sampling_zero_rate_always_due():
    c = SampleClock(0)
    assert c.due(0) and c.due(0.001)


def test_backoff_exponential_capped_and_reset():
    b = Backoff(1, 8, jitter=0, rng=lambda: 0.5)
    assert [b.next() for _ in range(5)] == [1, 2, 4, 8, 8]
    b.reset()
    assert b.next() == 1


def test_backoff_jitter_bounds():
    b = Backoff(10, 10, jitter=0.2, rng=lambda: 1.0)
    assert abs(b.next() - 12) < 1e-9


def test_source_kinds():
    assert is_file_source("file:///data/mock-videos/gate.mp4")
    assert is_file_source("/data/x.mp4")
    assert not is_file_source("rtsp://h/s")
    assert not is_file_source("http://h/mjpeg")
    assert normalize_source("file:///data/x.mp4") == "/data/x.mp4"


def test_redact():
    assert redact("rtsp://admin:pw@10.0.0.5:554/s") == "rtsp://***@10.0.0.5:554/s"
    assert redact("rtsp://10.0.0.5/s") == "rtsp://10.0.0.5/s"
