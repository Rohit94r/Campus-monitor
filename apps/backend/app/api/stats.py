"""Stats API: dashboard overview."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.deps import Principal, get_db, require_role
from app.services import stats as svc

router = APIRouter(tags=["stats"])


@router.get("/stats/overview")
def stats_overview(
    db: Session = Depends(get_db), _: Principal = Depends(require_role("viewer"))
) -> dict[str, Any]:
    return svc.overview(db)
