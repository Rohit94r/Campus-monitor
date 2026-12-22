from worker.tracker import Detection, IoUTracker, iou


def D(x, q=0.9, y=0, w=100, h=100):
    return Detection((x, y, w, h), q, payload={"x": x})


def mk(**kw):
    return IoUTracker(
        "cam", iou_threshold=0.3, max_age=3, quality_window=3, recognize_interval=10, **kw
    )


def test_iou_basic():
    assert iou((0, 0, 10, 10), (0, 0, 10, 10)) == 1.0
    assert iou((0, 0, 10, 10), (20, 20, 10, 10)) == 0.0
    assert abs(iou((0, 0, 10, 10), (5, 0, 10, 10)) - (50 / 150)) < 1e-9


def test_same_track_and_window_send_best():
    t = mk()
    assert t.update(0, [D(0, 0.5)]) == []
    assert t.update(1, [D(5, 0.9)]) == []
    sends = t.update(2, [D(10, 0.7)])
    assert len(sends) == 1
    s = sends[0]
    assert s.track_id == "cam:1" and s.reason == "window"
    assert s.quality == 0.9 and s.payload["x"] == 5
    assert len(t.tracks) == 1


def test_resend_only_after_interval():
    t = mk()
    for i in range(3):
        t.update(i, [D(0)])
    for i in range(3, 12):  # still visible, within interval
        assert t.update(i, [D(0)]) == []
    sends = t.update(12.5, [D(0)])
    assert [s.reason for s in sends] == ["interval"]


def test_separate_faces_get_separate_tracks():
    t = mk()
    t.update(0, [D(0), D(500)])
    assert set(t.tracks) == {"cam:1", "cam:2"}
    t.update(1, [D(500), D(0)])  # order swapped, still matched by IoU
    assert set(t.tracks) == {"cam:1", "cam:2"}


def test_greedy_prefers_highest_iou():
    t = mk()
    t.update(0, [D(0)])
    t.update(1, [D(60), D(5)])  # 5 overlaps far more than 60
    assert t.tracks["cam:1"].bbox[0] == 5
    assert len(t.tracks) == 2


def test_track_end_flushes_pending_once():
    t = mk()
    t.update(0, [D(0, 0.8)])  # 1 good frame < window
    sends = t.update(5, [])  # age > 3
    assert len(sends) == 1 and sends[0].reason == "track_end"
    assert t.tracks == {}


def test_no_quality_frames_send_nothing():
    t = mk()
    for i in range(5):
        assert t.update(i, [Detection((0, 0, 100, 100), None)]) == []
    assert t.update(20, []) == []


def test_track_end_after_already_sent_does_not_resend():
    t = mk()
    for i in range(3):
        t.update(i, [D(0)])
    t.update(3, [D(0)])  # pending best after send
    assert t.update(10, []) == []


def test_new_track_after_gap():
    t = mk()
    t.update(0, [D(0)])
    t.update(10, [D(0)])  # old track expired (flushed), new id
    assert "cam:2" in t.tracks


def test_flush():
    t = mk()
    t.update(0, [D(0)])
    assert len(t.flush(1)) == 1
    assert t.tracks == {}
