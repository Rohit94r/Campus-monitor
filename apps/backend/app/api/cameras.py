"""Cameras API: CRUD (rtsp_url masked for non-admins) and status (docs/api-spec.md)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.deps import Principal, get_db, require_role
from app.models.enums import ROLE_RANK, UserRole
from app.schemas.cameras import CameraCreate, CameraOut, CameraStatusOut, CameraUpdate
from app.services import cameras as svc

router = APIRouter(tags=["cameras"])


def _is_admin(p: Principal) -> bool:
    return ROLE_RANK.get(UserRole(p.role), 0) >= ROLE_RANK[UserRole.admin]


# NOTE: static path /cameras/status is declared before /cameras/{camera_id}.
@router.get("/cameras/status", response_model=list[CameraStatusOut])
def camera_status(db: Session = Depends(get_db), _: Principal = Depends(require_role("viewer"))):
    return svc.camera_status_list(db)


@router.get("/cameras", response_model=list[CameraOut])
def list_cameras(
    active: bool | None = None,
    kind: str | None = Query(None, pattern="^(cctv|mobile)$"),
    zone: str | None = Query(
        None, pattern="^(gate|entrance|corridor|classroom|common|perimeter|other)$"
    ),
    db: Session = Depends(get_db),
    who: Principal = Depends(require_role("viewer")),
):
    admin = _is_admin(who)
    return [
        svc.to_out(c, admin=admin)
        for c in svc.list_cameras(db, active=active, kind=kind, zone=zone)
    ]


@router.post("/cameras", response_model=CameraOut, status_code=201)
def create_camera(
    body: CameraCreate,
    request: Request,
    db: Session = Depends(get_db),
    who: Principal = Depends(require_role("operator")),
):
    cam = svc.create_camera(db, body, who, request)
    return svc.to_out(cam, admin=_is_admin(who))


@router.get("/cameras/{camera_id}", response_model=CameraOut)
def get_camera(
    camera_id: uuid.UUID,
    db: Session = Depends(get_db),
    who: Principal = Depends(require_role("viewer")),
):
    return svc.to_out(svc.get_camera_or_404(db, camera_id), admin=_is_admin(who))


@router.patch("/cameras/{camera_id}", response_model=CameraOut)
def update_camera(
    camera_id: uuid.UUID,
    body: CameraUpdate,
    request: Request,
    db: Session = Depends(get_db),
    who: Principal = Depends(require_role("operator")),
):
    cam = svc.update_camera(db, svc.get_camera_or_404(db, camera_id), body, who, request)
    return svc.to_out(cam, admin=_is_admin(who))


@router.delete("/cameras/{camera_id}", status_code=204)
def delete_camera(
    camera_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    who: Principal = Depends(require_role("admin")),
):
    svc.delete_camera(db, svc.get_camera_or_404(db, camera_id), who, request)
    return Response(status_code=204)
