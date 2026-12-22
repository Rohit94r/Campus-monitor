"""Enrollment API: image upload, bulk import, reindex (docs/api-spec.md)."""

from __future__ import annotations

import io
import uuid
import zipfile

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import Principal, get_db, require_role
from app.core.errors import APIError
from app.schemas.persons import (
    BulkReport,
    BulkRequest,
    EnrollResponse,
    ReindexOut,
)
from app.services import enrollment as svc
from app.services import persons as persons_svc

router = APIRouter(tags=["enrollment"])

MAX_FILES_PER_REQUEST = 5


async def _read_capped(upload: UploadFile, limit: int) -> bytes:
    data = await upload.read(limit + 1)  # +1 so oversize is detectable without buffering it all
    return data


@router.post("/persons/{person_id}/images", response_model=EnrollResponse)
async def upload_images(
    person_id: uuid.UUID,
    request: Request,
    files: list[UploadFile] = File(...),
    force: bool = False,
    db: Session = Depends(get_db),
    actor: Principal = Depends(require_role("operator")),
):
    """Upload 1-5 JPEG/PNG images. Per-file results are returned with HTTP 200.

    A face that already matches a DIFFERENT enrolled person at >= MATCH_THRESHOLD is refused
    (status `failed`, reason `POSSIBLE_DUPLICATE_IDENTITY`, with `possible_duplicate_identity`)
    unless `?force=true`, because one face under two identities corrupts 1:N results."""
    if not 1 <= len(files) <= MAX_FILES_PER_REQUEST:
        raise APIError(
            422, "VALIDATION_ERROR", f"Send between 1 and {MAX_FILES_PER_REQUEST} files per request"
        )
    limit = get_settings().max_upload_bytes
    items = [
        svc.UploadItem(f.filename or "upload", await _read_capped(f, limit), f.content_type)
        for f in files
    ]
    person = persons_svc.get_person_or_404(db, person_id)
    results = await run_in_threadpool(
        svc.enroll_images, db, person, items, actor=actor, request=request, strict=not force
    )
    count = persons_svc.image_counts(db, [person.id]).get(person.id, 0)
    return EnrollResponse(results=results, image_count=count)


@router.post("/enrollment/bulk", response_model=BulkReport)
async def bulk_import(
    request: Request,
    db: Session = Depends(get_db),
    actor: Principal = Depends(require_role("admin")),
):
    """Server-side folder import (JSON `{"root_path": "/enrollment"}`) or multipart zip `archive`
    with the students/ + teachers/ layout. Synchronous; capped at 200 images (413 above)."""
    ctype = request.headers.get("content-type", "")
    if ctype.startswith("multipart/form-data"):
        form = await request.form()
        archive = form.get("archive")
        if archive is None or not hasattr(archive, "read"):
            raise APIError(422, "VALIDATION_ERROR", "multipart field 'archive' (zip) is required")
        strict = str(form.get("strict", "false")).lower() in ("1", "true", "yes")
        consent = str(form["consent_reference"])[:255] if form.get("consent_reference") else None
        raw = await archive.read(256 * 1024 * 1024 + 1)
        if len(raw) > 256 * 1024 * 1024:
            raise APIError(413, "PAYLOAD_TOO_LARGE", "Archive exceeds 256 MB")
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile:
            raise APIError(422, "VALIDATION_ERROR", "archive is not a valid zip") from None

        def _run_zip():
            folders = svc.scan_zip(zf)
            return svc.bulk_import(
                db, folders, actor=actor, request=request, strict=strict, consent_reference=consent
            )

        return await run_in_threadpool(_run_zip)

    try:
        body = BulkRequest.model_validate(await request.json() if await request.body() else {})
    except (ValidationError, ValueError) as exc:
        raise APIError(422, "VALIDATION_ERROR", f"Invalid body: {exc}") from None
    root = svc.resolve_server_root(body.root_path)

    def _run_root():
        folders = svc.scan_root(root)
        return svc.bulk_import(
            db,
            folders,
            actor=actor,
            request=request,
            strict=body.strict,
            consent_reference=body.consent_reference,
        )

    return await run_in_threadpool(_run_root)


@router.post("/enrollment/reindex", response_model=ReindexOut)
async def reindex(
    request: Request,
    db: Session = Depends(get_db),
    actor: Principal = Depends(require_role("admin")),
):
    """Re-embed all stored enrollment images with the current engine."""
    return await run_in_threadpool(svc.reindex_all, db, actor, request)
