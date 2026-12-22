"""Enrollment: image upload -> engine face -> person_images, bulk import, reindex.

Rules (docs/contracts.md s16): exactly one face per image; SHA-256 makes re-uploads idempotent
(`duplicate`, not an error); at most 5 enrolled images per person; per-image failures never abort
a batch; a face that already matches a DIFFERENT enrolled person at >= MATCH_THRESHOLD is reported
as `possible_duplicate_identity` (and refused only in strict mode).

Bulk folder naming rule: `<person_code>_<Full_Name>` - split on the FIRST underscore; underscores in
the remainder become spaces (`S1001_Asha_Patel` -> code `S1001`, name `Asha Patel`). A folder with
no underscore uses the whole folder name as both code and name.
"""

from __future__ import annotations

import hashlib
import io
import re
import uuid
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi import Request
from PIL import Image, UnidentifiedImageError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import Principal
from app.core.errors import APIError
from app.core.logging import get_logger
from app.models import FaceEmbedding, Person, PersonImage
from app.models.enums import ImageStatus
from app.recognition.base import (
    EngineError,
    MultipleFacesError,
    NoFaceError,
)
from app.schemas.persons import PERSON_CODE_PATTERN, PersonCreate
from app.services import persons as persons_svc
from app.services.persons import MAX_IMAGES_PER_PERSON, audit, get_engine_, get_store

log = get_logger(__name__)

IMAGE_EXTS = {".jpg", ".jpeg", ".png"}
FORMAT_TO_MIME = {"JPEG": "image/jpeg", "PNG": "image/png"}
MIME_TO_EXT = {"image/jpeg": "jpg", "image/png": "png"}
MAX_PIXELS = 50_000_000
MAX_BULK_IMAGES = 200  # synchronous bulk import cap (api-spec: larger -> 413)
MAX_ZIP_UNCOMPRESSED = 512 * 1024 * 1024
_CODE_RE = re.compile(PERSON_CODE_PATTERN)


@dataclass
class UploadItem:
    filename: str
    data: bytes
    declared_type: str | None = None


# ---- validation -------------------------------------------------------------------------
def inspect_image(item: UploadItem) -> tuple[str, int, int]:
    """Return (mime, width, height) or raise ValueError(reason_code)."""
    settings = get_settings()
    if len(item.data) > settings.max_upload_bytes:
        raise ValueError("PAYLOAD_TOO_LARGE")
    if not item.data:
        raise ValueError("EMPTY_FILE")
    try:
        with Image.open(io.BytesIO(item.data)) as img:
            fmt, (w, h) = img.format, img.size
            if w * h > MAX_PIXELS:
                raise ValueError("PAYLOAD_TOO_LARGE")
            img.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
        raise ValueError("UNSUPPORTED_MEDIA_TYPE") from None
    mime = FORMAT_TO_MIME.get(fmt or "")
    if mime is None or mime not in settings.allowed_image_types_list:
        raise ValueError("UNSUPPORTED_MEDIA_TYPE")
    if item.declared_type and item.declared_type.lower() not in settings.allowed_image_types_list:
        raise ValueError("UNSUPPORTED_MEDIA_TYPE")
    return mime, w, h


def _other_identity(db: Session, engine, data: bytes, person: Person) -> dict[str, Any] | None:
    """Does this face already match a DIFFERENT enrolled person at >= MATCH_THRESHOLD?"""
    others = db.scalar(
        select(func.count())
        .select_from(PersonImage)
        .where(PersonImage.person_id != person.id, PersonImage.status == "enrolled")
    )
    if not others:
        return None
    match_thr, _ = get_settings().thresholds_for(engine.name)
    try:
        found = engine.identify(data, top_k=3)
    except EngineError:
        return None  # best effort; enrollment itself will surface real engine problems
    if not found:
        return None
    for cand in found[0][1]:
        if cand.subject_key != person.person_code and cand.confidence >= match_thr:
            other = persons_svc.get_person_by_code(db, cand.subject_key)
            if other is not None:
                return {
                    "person_id": other.id,
                    "person_code": other.person_code,
                    "confidence": round(float(cand.confidence), 4),
                }
    return None


def _cleanup_engine_face(engine, face_id: str | None) -> None:
    if not face_id:
        return
    try:
        engine.delete_face(face_id)
    except Exception as exc:  # noqa: BLE001 - best-effort compensation
        log.warning("enroll_cleanup_failed", error=str(exc))


# ---- enrollment -------------------------------------------------------------------------
def enroll_images(
    db: Session,
    person: Person,
    items: list[UploadItem],
    *,
    actor: Principal | None,
    request: Request | None = None,
    limit_mode: str = "error",  # error -> 409 IMAGE_LIMIT; skip -> extra files `skipped_limit`
    strict: bool = False,
) -> list[dict[str, Any]]:
    settings = get_settings()
    if settings.require_consent and person.consent_recorded_at is None:
        raise APIError(
            422,
            "CONSENT_REQUIRED",
            "Record consent for this person (PATCH consent_recorded_at) before enrolling photos",
            {"person_id": str(person.id)},
        )
    engine = get_engine_()
    store = get_store()

    existing = {
        sha: iid
        for sha, iid in db.execute(
            select(PersonImage.sha256, PersonImage.id).where(PersonImage.person_id == person.id)
        )
    }
    enrolled_count = persons_svc.image_counts(db, [person.id]).get(person.id, 0)

    results: list[dict[str, Any] | None] = [None] * len(items)
    prepared: list[tuple[int, UploadItem, str, str, int, int]] = []
    seen_batch: dict[str, uuid.UUID | None] = {}
    for idx, item in enumerate(items):
        sha = hashlib.sha256(item.data).hexdigest()
        if sha in existing:
            results[idx] = {
                "filename": item.filename,
                "status": "duplicate",
                "image_id": existing[sha],
            }
            continue
        if sha in seen_batch:
            results[idx] = {"filename": item.filename, "status": "duplicate", "image_id": None}
            continue
        try:
            mime, w, h = inspect_image(item)
        except ValueError as exc:
            results[idx] = {"filename": item.filename, "status": "failed", "reason": str(exc)}
            continue
        seen_batch[sha] = None
        prepared.append((idx, item, sha, mime, w, h))

    room = MAX_IMAGES_PER_PERSON - enrolled_count
    if len(prepared) > room:
        if limit_mode == "error":
            raise APIError(
                409,
                "IMAGE_LIMIT",
                f"At most {MAX_IMAGES_PER_PERSON} enrolled images per person "
                f"({enrolled_count} already enrolled)",
                {"enrolled": enrolled_count, "max": MAX_IMAGES_PER_PERSON, "new": len(prepared)},
            )
        for idx, item, *_ in prepared[max(room, 0) :]:
            results[idx] = {"filename": item.filename, "status": "skipped_limit"}
        prepared = prepared[: max(room, 0)]

    enrolled_ids: list[str] = []
    for idx, item, sha, mime, w, h in prepared:
        res: dict[str, Any] = {"filename": item.filename}
        results[idx] = res
        face_id: str | None = None
        image_id = uuid.uuid4()
        key = f"enrollment/{person.id}/{image_id}.{MIME_TO_EXT[mime]}"
        try:
            faces = engine.detect(item.data)
            if not faces:
                raise NoFaceError("no face")
            if len(faces) > 1:
                raise MultipleFacesError("multiple faces")
            if min(faces[0].bbox.w, faces[0].bbox.h) < settings.min_face_size_mobile:
                res.update(status="failed", reason="FACE_TOO_SMALL")
                continue
            dup = _other_identity(db, engine, item.data, person)
            if dup:
                res["possible_duplicate_identity"] = dup
                if strict:
                    res.update(status="failed", reason="POSSIBLE_DUPLICATE_IDENTITY")
                    continue
            face_id = engine.enroll_face(person.person_code, item.data)
            store.put(key, item.data, mime)
            db.add(
                PersonImage(
                    id=image_id,
                    person_id=person.id,
                    storage_key=key,
                    sha256=sha,
                    engine=engine.name,
                    engine_face_id=face_id,
                    original_filename=(item.filename or "")[:255] or None,
                    width=w,
                    height=h,
                    quality_json={
                        "det_score": round(float(faces[0].score), 4),
                        "face_size": min(faces[0].bbox.w, faces[0].bbox.h),
                    },
                    status=ImageStatus.enrolled.value,
                )
            )
            db.flush()
            _link_embedding(db, face_id, image_id)
            db.commit()
            res.update(status="enrolled", image_id=image_id)
            enrolled_ids.append(str(image_id))
        except NoFaceError:
            res.update(status="failed", reason="NO_FACE_DETECTED")
        except MultipleFacesError:
            res.update(status="failed", reason="MULTIPLE_FACES")
        except EngineError as exc:
            log.warning("enroll_engine_error", error=str(exc))
            res.update(status="failed", reason="ENGINE_UNAVAILABLE")
        except IntegrityError:  # concurrent identical upload
            db.rollback()
            _cleanup_engine_face(engine, face_id)
            store.delete(key)
            res.update(status="duplicate")
        except Exception:
            db.rollback()
            _cleanup_engine_face(engine, face_id)
            store.delete(key)
            raise

    n_ok = len(enrolled_ids)
    audit(
        db,
        actor,
        "person.image.add",
        "person",
        str(person.id),
        {
            "person_code": person.person_code,
            "enrolled": n_ok,
            "duplicate": sum(1 for r in results if r and r["status"] == "duplicate"),
            "failed": sum(1 for r in results if r and r["status"] == "failed"),
            "image_ids": enrolled_ids,
        },
        request,
    )
    db.commit()
    return [r for r in results if r is not None]


def _link_embedding(db: Session, face_id: str | None, image_id: uuid.UUID) -> None:
    """opencv_sface: point the embedding row at its person_images row (no-op for other engines)."""
    try:
        emb = db.get(FaceEmbedding, uuid.UUID(str(face_id)))
    except (ValueError, TypeError):
        return
    if emb is not None and emb.person_image_id is None:
        emb.person_image_id = image_id


def delete_image(
    db: Session,
    person: Person,
    image_id: uuid.UUID,
    actor: Principal | None,
    request: Request | None = None,
) -> None:
    image = db.get(PersonImage, image_id)
    if image is None or image.person_id != person.id:
        raise APIError(404, "NOT_FOUND", "Image not found")
    if image.engine_face_id:
        try:
            get_engine_().delete_face(image.engine_face_id)
        except EngineError as exc:
            raise APIError(
                503, "ENGINE_UNAVAILABLE", f"Engine could not delete face: {exc}"
            ) from exc
    for emb in db.scalars(
        select(FaceEmbedding).where(FaceEmbedding.person_image_id == image.id)
    ).all():
        db.delete(emb)
    get_store().delete(image.storage_key)
    db.delete(image)
    audit(
        db,
        actor,
        "person.image.delete",
        "person",
        str(person.id),
        {"person_code": person.person_code, "image_id": str(image_id)},
        request,
    )
    db.commit()


def reindex_all(
    db: Session, actor: Principal | None, request: Request | None = None
) -> dict[str, int]:
    """Re-embed every enrolled image from storage with the CURRENT engine."""
    engine = get_engine_()
    store = get_store()
    ok = failed = 0
    images = db.scalars(
        select(PersonImage).where(PersonImage.status == ImageStatus.enrolled.value)
    ).all()
    for img in images:
        person = db.get(Person, img.person_id)
        try:
            data = store.get(img.storage_key)
            if person is None:
                raise EngineError("orphan image")
            old_face, old_engine = img.engine_face_id, img.engine
            if old_face and old_engine == engine.name:
                engine.delete_face(old_face)
            new_face = engine.enroll_face(person.person_code, data)
            if old_engine != engine.name:  # previous engine's template is ours only for sface
                for emb in db.scalars(
                    select(FaceEmbedding).where(FaceEmbedding.person_image_id == img.id)
                ).all():
                    if str(emb.id) != str(new_face):
                        db.delete(emb)
            img.engine, img.engine_face_id = engine.name, new_face
            db.flush()
            _link_embedding(db, new_face, img.id)
            db.commit()
            ok += 1
        except Exception as exc:  # noqa: BLE001 - per-image failure must not abort the run
            db.rollback()
            failed += 1
            log.warning("reindex_failed", image_id=str(img.id), error=str(exc))
    audit(
        db,
        actor,
        "engine.reindex",
        "engine",
        engine.name,
        {"reindexed": ok, "failed": failed},
        request,
    )
    db.commit()
    return {"reindexed": ok, "failed": failed}


# ---- bulk import ------------------------------------------------------------------------
def parse_folder_name(folder: str) -> tuple[str, str]:
    """`<code>_<Name_With_Underscores>` -> (code, 'Name With Underscores')."""
    folder = folder.strip()
    if "_" not in folder:
        return folder, folder
    code, _, rest = folder.partition("_")
    name = " ".join(p for p in rest.replace("_", " ").split() if p)
    return code, name or code


@dataclass
class BulkFolder:
    role: str  # student | teacher
    dirname: str
    code: str
    name: str
    files: list[tuple[str, Callable[[], bytes]]] = field(default_factory=list)  # sorted by name


def _role_for(top: str) -> str | None:
    return {"students": "student", "teachers": "teacher"}.get(top.lower())


def scan_root(root: Path) -> list[BulkFolder]:
    """Walk <root>/students/<id_name>/*.jpg and <root>/teachers/<id_name>/*.jpg."""
    folders: list[BulkFolder] = []
    for top in sorted(p for p in root.iterdir() if p.is_dir()):
        role = _role_for(top.name)
        if role is None:
            continue
        for d in sorted(p for p in top.iterdir() if p.is_dir()):
            code, name = parse_folder_name(d.name)
            files = sorted(
                (f for f in d.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTS),
                key=lambda f: f.name,
            )
            folders.append(
                BulkFolder(role, d.name, code, name, [(f.name, f.read_bytes) for f in files])
            )
    return folders


def scan_zip(zf: zipfile.ZipFile) -> list[BulkFolder]:
    """Same layout inside a zip. Rejects absolute/traversal names and zip bombs."""
    total = 0
    tree: dict[tuple[str, str], list[tuple[str, Callable[[], bytes]]]] = {}
    entries: list[tuple[zipfile.ZipInfo, tuple[str, ...]]] = []
    for info in zf.infolist():
        if info.is_dir():
            continue
        total += info.file_size
        if total > MAX_ZIP_UNCOMPRESSED:
            raise APIError(413, "PAYLOAD_TOO_LARGE", "Archive too large when uncompressed")
        path = PurePosixPath(info.filename.replace("\\", "/"))
        if path.is_absolute() or ".." in path.parts:
            raise APIError(422, "VALIDATION_ERROR", f"Unsafe path in archive: {info.filename}")
        entries.append((info, path.parts))
    # Strip ONE common wrapper directory (e.g. enrollment/students/...), ignoring macOS junk.
    real = [p for _, p in entries if p and p[0] != "__MACOSX"]
    if real and all(len(p) > 1 for p in real) and len({p[0] for p in real}) == 1:
        if _role_for(real[0][0]) is None:
            entries = [(i, p[1:]) for i, p in entries if p and p[0] == real[0][0]]
    for info, parts in entries:
        path = PurePosixPath(*parts) if parts else PurePosixPath(".")
        if len(parts) != 3 or _role_for(parts[0]) is None:
            continue
        if path.suffix.lower() not in IMAGE_EXTS:
            continue
        tree.setdefault((parts[0], parts[1]), []).append((parts[2], lambda i=info: zf.read(i)))
    folders = []
    for (top, dirname), files in sorted(tree.items()):
        code, name = parse_folder_name(dirname)
        folders.append(
            BulkFolder(
                _role_for(top) or "student", dirname, code, name, sorted(files, key=lambda f: f[0])
            )
        )
    return folders


def resolve_server_root(root_path: str) -> Path:
    """The requested root must be inside ENROLLMENT_ROOT (allowlist; blocks path traversal)."""
    allowed = Path(get_settings().enrollment_root).resolve()
    try:
        root = Path(root_path).resolve()
    except (OSError, RuntimeError):
        raise APIError(422, "VALIDATION_ERROR", "Invalid root_path") from None
    if root != allowed and allowed not in root.parents:
        raise APIError(403, "FORBIDDEN", "root_path must be inside the enrollment root")
    if not root.is_dir():
        raise APIError(404, "NOT_FOUND", "root_path does not exist")
    return root


def bulk_import(
    db: Session,
    folders: list[BulkFolder],
    *,
    actor: Principal | None,
    request: Request | None = None,
    strict: bool = False,
    consent_reference: str | None = None,
    max_images: int | None = MAX_BULK_IMAGES,
) -> dict[str, Any]:
    if get_settings().require_consent and not (consent_reference and consent_reference.strip()):
        raise APIError(
            422,
            "CONSENT_REQUIRED",
            "Bulk import requires consent_reference (consent form/batch reference) when REQUIRE_CONSENT is on",
        )
    n_images = sum(min(len(f.files), MAX_IMAGES_PER_PERSON) for f in folders)
    if max_images is not None and n_images > max_images:
        raise APIError(
            413,
            "PAYLOAD_TOO_LARGE",
            f"Synchronous bulk import is capped at {max_images} images; use scripts/bulk_enroll.py",
            {"images": n_images},
        )
    report: dict[str, Any] = {
        "persons_created": 0,
        "persons_existing": 0,
        "images_enrolled": 0,
        "images_duplicate": 0,
        "images_skipped_limit": 0,
        "images_failed": [],
        "possible_duplicate_identities": [],
        "persons": [],
    }
    now = datetime.now(UTC)
    for folder in folders:
        rel = f"{folder.role}s/{folder.dirname}"
        if not _CODE_RE.match(folder.code):
            report["images_failed"].append({"path": rel, "reason": "INVALID_PERSON_CODE"})
            continue
        person = persons_svc.get_person_by_code(db, folder.code)
        created = False
        if person is None:
            person = persons_svc.create_person(
                db,
                PersonCreate(
                    person_code=folder.code,
                    name=folder.name[:200],
                    role=folder.role,
                    consent_recorded_at=now if consent_reference else None,
                    consent_reference=consent_reference,
                ),
                actor,
                request,
            )
            created = True
            report["persons_created"] += 1
        else:
            report["persons_existing"] += 1
            if get_settings().require_consent and person.consent_recorded_at is None:
                report["images_failed"].append({"path": rel, "reason": "CONSENT_REQUIRED"})
                continue
        items: list[UploadItem] = []
        for fname, loader in folder.files:
            try:
                items.append(UploadItem(fname, loader()))
            except OSError as exc:
                report["images_failed"].append(
                    {"path": f"{rel}/{fname}", "reason": f"READ_ERROR: {exc}"}
                )
        results = enroll_images(
            db, person, items, actor=actor, request=request, limit_mode="skip", strict=strict
        )
        summary = {
            "person_code": person.person_code,
            "created": created,
            "enrolled": 0,
            "duplicate": 0,
        }
        for r in results:
            path = f"{rel}/{r['filename']}"
            st = r["status"]
            if st == "enrolled":
                report["images_enrolled"] += 1
                summary["enrolled"] += 1
            elif st == "duplicate":
                report["images_duplicate"] += 1
                summary["duplicate"] += 1
            elif st == "skipped_limit":
                report["images_skipped_limit"] += 1
            else:
                report["images_failed"].append({"path": path, "reason": r.get("reason", "FAILED")})
            if r.get("possible_duplicate_identity"):
                d = r["possible_duplicate_identity"]
                report["possible_duplicate_identities"].append(
                    {
                        "path": path,
                        "other_person_code": d["person_code"],
                        "confidence": d["confidence"],
                    }
                )
        report["persons"].append(summary)
    audit(
        db,
        actor,
        "enrollment.bulk",
        "enrollment",
        None,
        {k: v for k, v in report.items() if isinstance(v, int)} | {"strict": strict},
        request,
    )
    db.commit()
    return report
