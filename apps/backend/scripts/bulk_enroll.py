#!/usr/bin/env python
"""Bulk-enroll persons from an enrollment folder tree.

Layout (default root /enrollment, i.e. ./data/enrollment on the host):

    <root>/students/<student_id>_<Full_Name>/*.jpg|jpeg|png
    <root>/teachers/<teacher_id>_<Full_Name>/*.jpg|jpeg|png

Folder naming rule: split on the FIRST underscore. Left part = person_code (letters, digits, '.', '-'), the rest = name with underscores turned into spaces:
`S1001_Asha_Patel` -> code `S1001`, name `Asha Patel`. No underscore -> code = name = folder.

Modes
  http (default)   talks to a running backend: POST /persons + POST /persons/{id}/images.
                   Auth: --token / CF_TOKEN, or --username/--password (CF_USERNAME / CF_PASSWORD).
  --in-process     uses the backend services directly with DATABASE_URL (no HTTP, no login);
                   run it from apps/backend (or inside the backend container):
                       python scripts/bulk_enroll.py --in-process --root /enrollment

Idempotent: persons are upserted by person_code, identical images (SHA-256) are reported as
duplicates, max 5 images per person (first 5 by filename; extra ones are `skipped_limit`).
A face that matches a different enrolled person is flagged possible_duplicate_identity
(use --strict to refuse it). --dry-run only scans and prints what would be done.

Exit codes: 0 ok, 1 some images failed, 2 fatal error.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # make `app` importable

from app.services.enrollment import (  # noqa: E402
    MAX_IMAGES_PER_PERSON,
    BulkFolder,
    parse_folder_name,
    scan_root,
)

_ = parse_folder_name  # re-exported for callers/tests


def new_report() -> dict[str, Any]:
    return {
        "persons_created": 0,
        "persons_existing": 0,
        "images_enrolled": 0,
        "images_duplicate": 0,
        "images_skipped_limit": 0,
        "images_failed": [],
        "possible_duplicate_identities": [],
        "persons": [],
    }


def fold_results(report: dict[str, Any], rel: str, results: list[dict[str, Any]]) -> dict[str, int]:
    summary = {"enrolled": 0, "duplicate": 0}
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
        dup = r.get("possible_duplicate_identity")
        if dup:
            report["possible_duplicate_identities"].append(
                {
                    "path": path,
                    "other_person_code": dup["person_code"],
                    "confidence": dup["confidence"],
                }
            )
    return summary


def find_person_http(client, base: str, code: str) -> dict[str, Any] | None:
    """Exact person_code lookup; paginates through every page of the search results."""
    offset = 0
    while True:
        r = client.get(f"{base}/persons", params={"q": code, "limit": 100, "offset": offset})
        r.raise_for_status()
        data = r.json()
        for p in data["items"]:
            if p["person_code"].lower() == code.lower():
                return p
        offset += len(data["items"])
        if not data["items"] or offset >= data["total"]:
            return None


# ---- HTTP mode --------------------------------------------------------------------------
def run_http(folders: list[BulkFolder], args: argparse.Namespace) -> dict[str, Any]:
    import httpx

    base = args.base_url.rstrip("/") + "/api/v1"
    with httpx.Client(timeout=120, verify=not args.insecure) as client:
        token = args.token
        if not token:
            if not (args.username and args.password):
                raise SystemExit("error: provide --token or --username/--password (or CF_* env)")
            r = client.post(
                f"{base}/auth/login", json={"username": args.username, "password": args.password}
            )
            if r.status_code != 200:
                raise SystemExit(f"error: login failed ({r.status_code})")
            token = r.json()["access_token"]
        client.headers["Authorization"] = f"Bearer {token}"

        report = new_report()
        for folder in folders:
            rel = f"{folder.role}s/{folder.dirname}"
            person = find_person_http(client, base, folder.code)
            created = False
            if person is None:
                body = {"person_code": folder.code, "name": folder.name, "role": folder.role}
                if args.department:
                    body["department"] = args.department
                if args.consent_reference:
                    body["consent_reference"] = args.consent_reference
                    body["consent_recorded_at"] = datetime.now(UTC).isoformat()
                r = client.post(f"{base}/persons", json=body)
                if r.status_code != 201:
                    err = r.json().get("error", {}).get("code", r.status_code)
                    report["images_failed"].append({"path": rel, "reason": f"PERSON_{err}"})
                    continue
                person, created = r.json(), True
                report["persons_created"] += 1
            else:
                report["persons_existing"] += 1
            results: list[dict[str, Any]] = []
            # Same policy as in-process (limit_mode="skip"): send files in name order, one request
            # each; once the person is full the API answers 409 IMAGE_LIMIT and the rest are
            # reported as skipped_limit (duplicates do not consume room).
            full = False
            for fname, loader in folder.files:
                if full:
                    results.append({"filename": fname, "status": "skipped_limit"})
                    continue
                mime = mimetypes.guess_type(fname)[0] or "image/jpeg"
                r = client.post(
                    f"{base}/persons/{person['id']}/images",
                    files=[("files", (fname, loader(), mime))],
                )
                if r.status_code == 200:
                    results.extend(r.json()["results"])
                elif r.status_code == 409:
                    full = True
                    results.append({"filename": fname, "status": "skipped_limit"})
                else:
                    reason = r.json().get("error", {}).get("code", str(r.status_code))
                    results.append({"filename": fname, "status": "failed", "reason": reason})
            s = fold_results(report, rel, results)
            report["persons"].append({"person_code": folder.code, "created": created, **s})
        return report


# ---- in-process mode --------------------------------------------------------------------
def run_in_process(folders: list[BulkFolder], args: argparse.Namespace) -> dict[str, Any]:
    from app.core.db import session_scope
    from app.services.enrollment import bulk_import

    with session_scope() as db:
        return bulk_import(
            db,
            folders,
            actor=None,
            strict=args.strict,
            consent_reference=args.consent_reference,
            max_images=None,
        )


# ---- output -----------------------------------------------------------------------------
def print_table(report: dict[str, Any], out=None) -> None:
    out = out or sys.stdout
    rows = report.get("persons", [])
    out.write(f"{'person_code':<20} {'created':<8} {'enrolled':<9} {'duplicate':<9}\n")
    out.write("-" * 50 + "\n")
    for p in rows:
        out.write(
            f"{p['person_code']:<20} {'yes' if p.get('created') else 'no':<8} "
            f"{p.get('enrolled', 0):<9} {p.get('duplicate', 0):<9}\n"
        )
    out.write("-" * 50 + "\n")
    out.write(
        "persons created={persons_created} existing={persons_existing} | images enrolled="
        "{images_enrolled} duplicate={images_duplicate} skipped_limit={images_skipped_limit} "
        "failed={nf}\n".format(nf=len(report["images_failed"]), **report)
    )
    for f in report["images_failed"]:
        out.write(f"  FAILED  {f['path']}: {f['reason']}\n")
    for d in report.get("possible_duplicate_identities", []):
        out.write(
            f"  WARNING possible_duplicate_identity {d['path']} matches "
            f"{d['other_person_code']} ({d['confidence']})\n"
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=os.getenv("ENROLLMENT_ROOT", "/enrollment"))
    ap.add_argument("--in-process", action="store_true", help="use backend services directly")
    ap.add_argument("--dry-run", action="store_true", help="scan and print only")
    ap.add_argument("--strict", action="store_true", help="refuse possible duplicate identities")
    ap.add_argument("--json", action="store_true", help="print the JSON report instead of a table")
    ap.add_argument("--base-url", default=os.getenv("BASE_URL", "http://localhost:8080"))
    ap.add_argument("--token", default=os.getenv("CF_TOKEN"))
    ap.add_argument("--username", default=os.getenv("CF_USERNAME"))
    ap.add_argument("--password", default=os.getenv("CF_PASSWORD"))
    ap.add_argument("--department", default=None, help="department for newly created persons")
    ap.add_argument(
        "--consent-reference",
        default=None,
        help="consent form/batch reference; REQUIRED unless REQUIRE_CONSENT=false",
    )
    ap.add_argument("--insecure", action="store_true", help="do not verify TLS (dev only)")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = Path(args.root)
    if not root.is_dir():
        print(f"error: root not found: {root}", file=sys.stderr)
        return 2
    folders = scan_root(root)
    if args.dry_run:
        report = new_report()
        for f in folders:
            rel = f"{f.role}s/{f.dirname}"
            report["persons"].append(
                {"person_code": f.code, "created": False, "enrolled": len(f.files), "duplicate": 0}
            )
            if len(f.files) > MAX_IMAGES_PER_PERSON:
                report["images_skipped_limit"] += len(f.files) - MAX_IMAGES_PER_PERSON
            if not f.files:
                report["images_failed"].append({"path": rel, "reason": "NO_IMAGES"})
        print(f"DRY RUN: {len(folders)} person folder(s) found under {root}")
        print_table(report)
        return 0
    report = run_in_process(folders, args) if args.in_process else run_http(folders, args)
    if args.json:
        json.dump(report, sys.stdout, indent=2, default=str)
        print()
    else:
        print_table(report)
    return 1 if report["images_failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
