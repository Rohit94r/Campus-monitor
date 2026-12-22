"""Match decision (docs/contracts.md s4). Pure functions, no I/O."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

Status = Literal["identified", "needs_review", "unknown"]


@dataclass
class ScoredCandidate:
    person_id: uuid.UUID
    confidence: float  # normalised [0,1]
    native_score: float = 0.0
    person_code: str = ""


@dataclass
class Decision:
    status: Status
    person_id: uuid.UUID | None
    confidence: float  # best candidate's normalised confidence (0.0 if none)
    candidate_person_ids: list[uuid.UUID] = field(default_factory=list)


def check_thresholds(match_threshold: float, unknown_threshold: float) -> None:
    if not (0 < unknown_threshold <= match_threshold <= 1):
        raise ValueError("thresholds must satisfy 0 < UNKNOWN <= MATCH <= 1")


def decide(
    candidates: Sequence[ScoredCandidate], match_threshold: float, unknown_threshold: float
) -> Decision:
    """c >= MATCH -> identified; UNKNOWN <= c < MATCH -> needs_review (best candidate kept as
    provisional person); c < UNKNOWN or no candidates -> unknown (person_id None)."""
    ranked = sorted(candidates, key=lambda c: c.confidence, reverse=True)
    ids = [c.person_id for c in ranked]
    if not ranked:
        return Decision("unknown", None, 0.0, [])
    best = ranked[0]
    if best.confidence >= match_threshold:
        return Decision("identified", best.person_id, best.confidence, ids)
    if best.confidence >= unknown_threshold:
        return Decision("needs_review", best.person_id, best.confidence, ids)
    return Decision("unknown", None, best.confidence, ids)


DISPLAY = {
    "identified": "Identified",
    "needs_review": "Unknown / Needs review",
    "unknown": "Unknown",
    "confirmed": "Identified",
    "rejected": "Unknown",
}
