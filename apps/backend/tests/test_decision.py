import uuid

import pytest

from app.services.decision import ScoredCandidate, check_thresholds, decide

M, U = 0.80, 0.60


def sc(conf):
    return ScoredCandidate(uuid.uuid4(), conf)


def test_no_candidates_is_unknown():
    d = decide([], M, U)
    assert (d.status, d.person_id, d.confidence, d.candidate_person_ids) == (
        "unknown",
        None,
        0.0,
        [],
    )


@pytest.mark.parametrize(
    "conf,status",
    [
        (1.0, "identified"),
        (0.80, "identified"),  # boundary inclusive
        (0.7999, "needs_review"),
        (0.60, "needs_review"),  # boundary inclusive
        (0.5999, "unknown"),
        (0.0, "unknown"),
    ],
)
def test_threshold_boundaries(conf, status):
    c = sc(conf)
    d = decide([c], M, U)
    assert d.status == status
    assert d.confidence == conf
    if status == "unknown":
        assert d.person_id is None
        assert d.candidate_person_ids == [c.person_id]  # kept for audit only
    else:
        assert d.person_id == c.person_id


def test_best_candidate_is_chosen_regardless_of_order():
    lo, hi = sc(0.65), sc(0.9)
    d = decide([lo, hi], M, U)
    assert d.person_id == hi.person_id and d.status == "identified"
    assert d.candidate_person_ids == [hi.person_id, lo.person_id]


def test_equal_thresholds_have_no_review_band():
    assert decide([sc(0.8)], 0.8, 0.8).status == "identified"
    assert decide([sc(0.79)], 0.8, 0.8).status == "unknown"


def test_check_thresholds():
    check_thresholds(0.8, 0.6)
    check_thresholds(0.8, 0.8)
    for bad in [(0.5, 0.6), (0.8, 0.0), (1.1, 0.5)]:
        with pytest.raises(ValueError):
            check_thresholds(*bad)
