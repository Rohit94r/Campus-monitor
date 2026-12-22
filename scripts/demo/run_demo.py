#!/usr/bin/env python3
"""End-to-end demo / acceptance check against a LIVE stack (see run_demo.sh).

Steps: wait for health -> seed users+cameras -> bulk enroll data/demo/enrollment ->
recognize held-out probes via POST /recognize (source=mobile_camera) -> wait for the worker to log
RTSP/video sightings from cam1/cam2 -> check dedup spacing -> print a person timeline.
Exit code 0 only if all acceptance checks pass.

Tunable thresholds (env): DEMO_MIN_KNOWN_RATE (0.6), DEMO_MAX_WRONG_ID (0.0 of known probes),
DEMO_MAX_UNKNOWN_FALSE_ACCEPT (0), DEMO_MIN_RTSP_PERSONS_PER_CAM (2), WAIT_WORKER_SECONDS (300),
DEDUP_WINDOW_SECONDS (30), BASE_URL.
These defaults reflect the local opencv_sface engine on LFW stand-in data; tighten for CompreFace.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import seed  # noqa: E402

DEMO = ROOT / "data" / "demo"
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}  {detail}")
    return ok


def parse_ts(s: str) -> datetime:
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def wait_health(base: str, timeout: int) -> bool:
    end = time.time() + timeout
    last = ""
    while time.time() < end:
        try:
            r = httpx.get(f"{base}/health", timeout=5)
            last = r.text[:120]
            if r.status_code == 200:
                print(f"[demo] backend healthy: {last}")
                return True
        except httpx.HTTPError as exc:
            last = str(exc)[:120]
        time.sleep(3)
    print(f"[demo] health timeout; last: {last}")
    return False


def bulk_enroll(base: str, token: str) -> int:
    script = ROOT / "apps" / "backend" / "scripts" / "bulk_enroll.py"
    cmd = [sys.executable, str(script), "--root", str(DEMO / "enrollment"), "--base-url", base,
           "--token", token, "--consent-reference", "DEMO-LFW-TEST-ONLY", "--json"]  # fmt: skip
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode == 2:
        print(p.stdout[-800:], p.stderr[-800:])
        return -1
    try:
        rep = json.loads(p.stdout[p.stdout.index("{") :])
        print(
            f"[demo] enrollment: created={rep.get('persons_created')} existing={rep.get('persons_existing')} "
            f"enrolled={rep.get('images_enrolled')} duplicate={rep.get('images_duplicate')} "
            f"failed={len(rep.get('images_failed', []))}"
        )
        for f in rep.get("images_failed", []):
            print("   failed image:", f)
    except ValueError:
        print(p.stdout[-800:])
    return p.returncode


def recognize(api: seed.Api, path: Path, location: str) -> dict[str, Any]:
    r = api.send(
        "POST",
        f"{api.base}/api/v1/recognize",
        headers=api._h(),
        files_factory=lambda: {"image": (path.name, path.read_bytes(), "image/jpeg")},
        data={"location": location, "source": "mobile_camera"},
    )
    if r.status_code == 200:
        return r.json()
    try:
        code = r.json()["error"]["code"]
    except Exception:
        code = f"HTTP_{r.status_code}"
    if r.status_code == 429:
        code = "RATE_LIMITED"
    return {"status": "error", "error": code}


def mobile_phase(op: seed.Api, manifest: dict[str, Any]) -> None:
    print("\n== Mobile-camera recognition (POST /recognize, source=mobile_camera) ==")
    rows: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    total_known = correct = wrong = 0
    for p in manifest["persons"]:
        code = p["person_code"]
        for rel in p["probes"]:
            res = recognize(op, DEMO / rel, "Demo Mobile")
            total_known += 1
            st = res.get("status")
            got = (res.get("person") or {}).get("person_code")
            if st in ("identified", "confirmed") and got == code:
                correct += 1
                rows[code]["correct"] += 1
            elif st in ("identified", "confirmed"):
                wrong += 1
                rows[code]["wrong"] += 1
                print(f"   WRONG: {rel} -> {got} ({res.get('confidence')})")
            else:
                rows[code][res.get("error") or st or "?"] += 1
    unk_total = false_accept = 0
    unk_rows: dict[str, int] = defaultdict(int)
    for rel in manifest["unknown_probes"]:
        res = recognize(op, DEMO / rel, "Demo Mobile")
        unk_total += 1
        st = res.get("status")
        if st in ("identified", "confirmed"):
            false_accept += 1
            print(
                f"   FALSE ACCEPT: {rel} -> {(res.get('person') or {}).get('person_code')} ({res.get('confidence')})"
            )
        unk_rows[res.get("display") or res.get("error") or st or "?"] += 1

    print(
        f"{'person':8} {'probes':>6} {'correct':>8} {'wrong':>6} {'other (review/unknown/error)':>30}"
    )
    for p in manifest["persons"]:
        c = p["person_code"]
        r = rows[c]
        other = {k: v for k, v in r.items() if k not in ("correct", "wrong")}
        print(
            f"{c:8} {len(p['probes']):>6} {r['correct']:>8} {r['wrong']:>6} {json.dumps(other):>30}"
        )
    print(
        f"unknown probes ({unk_total}): outcomes={dict(unk_rows)} false_accepts={false_accept}"
    )
    recall = correct / total_known if total_known else 0
    limited = sum(r.get("RATE_LIMITED", 0) for r in rows.values())
    if limited:
        print(f"WARNING: {limited} probes were still rate limited after retries; "
              "raise RATE_LIMIT_RECOGNIZE or wait a minute and re-run (recall below is not model quality)")  # fmt: skip
    prec_den = correct + wrong + false_accept
    precision = correct / prec_den if prec_den else 0
    print(
        f"known recall={recall:.2f} precision={precision:.2f} (correct={correct} wrong={wrong} false_accept={false_accept})"
    )
    check("mobile: known recognized rate", recall >= float(os.getenv("DEMO_MIN_KNOWN_RATE", "0.6")),
          f"{recall:.2f}")  # fmt: skip
    check("mobile: wrong identification of known people",
          wrong / max(total_known, 1) <= float(os.getenv("DEMO_MAX_WRONG_ID", "0")), f"{wrong}")  # fmt: skip
    check("mobile: unknown not misidentified",
          false_accept <= int(os.getenv("DEMO_MAX_UNKNOWN_FALSE_ACCEPT", "0")), f"{false_accept}/{unk_total}")  # fmt: skip


def all_sightings(api: seed.Api, **params: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = api.get("/sightings", params={**params, "limit": 200, "offset": offset})
        out += page["items"]
        offset += 200
        if offset >= page["total"] or not page["items"]:
            return out


def rtsp_phase(
    op: seed.Api, manifest: dict[str, Any], cams: dict[str, Any], started: datetime
) -> None:
    print("\n== CCTV / RTSP mock ingestion (worker) ==")
    window = int(os.getenv("DEDUP_WINDOW_SECONDS", "30"))
    wait = int(os.getenv("WAIT_WORKER_SECONDS", "300"))
    need = int(os.getenv("DEMO_MIN_RTSP_PERSONS_PER_CAM", "2"))
    expected = {
        cam: {c for c in v["sequence"] if not c.startswith("unknown:")}
        for cam, v in manifest["videos"].items()
    }
    end = time.time() + wait
    per_cam: dict[str, list[dict[str, Any]]] = {}
    while True:
        per_cam = {}
        for code in ("cam1", "cam2"):
            cid = cams[code]["id"]
            per_cam[code] = all_sightings(
                op, camera_id=cid, source="cctv_rtsp", **{"from": started.isoformat()}
            )
        good = all(
            len({s["person"]["person_code"] for s in v if s.get("person")}) >= need
            for v in per_cam.values()
        )
        if good or time.time() > end:
            break
        print(
            f"   waiting for worker... counts={ {k: len(v) for k, v in per_cam.items()} }"
        )
        time.sleep(10)

    for code, items in per_cam.items():
        ident = [
            s
            for s in items
            if s.get("person") and s["status"] in ("identified", "confirmed")
        ]
        persons = {s["person"]["person_code"] for s in ident}
        correct = persons & expected[code]
        false_ids = persons - expected[code]
        unk = sum(1 for s in items if s["status"] in ("unknown", "needs_review"))
        print(
            f"   {code}: sightings={len(items)} identified_persons={sorted(persons)} unknown/review={unk}"
        )
        check(f"rtsp {code}: sightings logged with camera+timestamp", len(items) > 0,
              f"{len(items)} sightings")  # fmt: skip
        check(f"rtsp {code}: expected people recognized", len(correct) >= need,
              f"{sorted(correct)} of {sorted(expected[code])}")  # fmt: skip
        check(f"rtsp {code}: no unexpected identities (unknown not misidentified)", not false_ids,
              f"{sorted(false_ids)}")  # fmt: skip
        # dedup: same person+camera sightings must be >= window apart (seen_at vs previous last_seen_at)
        by_person: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for s in ident:
            by_person[s["person"]["person_code"]].append(s)
        violations = 0
        multi_hits = 0
        for lst in by_person.values():
            lst.sort(key=lambda s: parse_ts(s["seen_at"]))
            multi_hits += sum(1 for s in lst if (s.get("hit_count") or 1) > 1)
            for a, b in zip(lst, lst[1:], strict=False):
                gap = (
                    parse_ts(b["seen_at"]) - parse_ts(a["last_seen_at"] or a["seen_at"])
                ).total_seconds()
                if gap < window - 2:
                    violations += 1
        check(f"rtsp {code}: duplicates throttled by {window}s window", violations == 0,
              f"violations={violations}, merged_sightings(hit_count>1)={multi_hits}")  # fmt: skip


def timeline_phase(op: seed.Api, manifest: dict[str, Any]) -> None:
    print("\n== Person search + movement timeline ==")
    target = manifest["persons"][0]
    page = op.get("/persons", params={"q": target["person_code"]})
    found = [p for p in page["items"] if p["person_code"] == target["person_code"]]
    if not check("search: person found by code", bool(found), target["person_code"]):
        return
    pid = found[0]["id"]
    print(
        f"   {found[0]['name']} images={found[0].get('image_count')} last_seen={found[0].get('last_seen')}"
    )
    # pick the person with the most sightings for a richer timeline
    best, best_n = pid, -1
    for p in manifest["persons"]:
        f = op.get("/persons", params={"q": p["person_code"]})["items"]
        if not f:
            continue
        t = op.get(f"/persons/{f[0]['id']}/timeline", params={"limit": 1})
        if t["total"] > best_n:
            best, best_n = f[0]["id"], t["total"]
    tl = op.get(f"/persons/{best}/timeline", params={"limit": 50})
    print(f"   timeline for {tl['person']['name']} ({tl['total']} entries):")
    for it in tl["items"][:15]:
        print(f"     {it['seen_at']}  {it['location'] or it['camera_name']:<18} {it['source']:<13} "
              f"conf={it['confidence']:.2f} hits={it.get('hit_count')}")  # fmt: skip
    check(
        "timeline: movement history present", tl["total"] >= 1, f"{tl['total']} entries"
    )
    ls = op.get(f"/persons/{best}/last-seen")
    check(
        "last-seen: available",
        bool(ls.get("last_seen")),
        json.dumps(ls.get("last_seen"))[:100],
    )
    rq = op.get("/review", params={"limit": 1})
    print(f"   review queue size: {rq['total']}")
    ov = op.get("/stats/overview")
    print(
        f"   overview: persons={ov['persons']['total']} sightings_today={ov['sightings']['today']} engine={ov['engine']}"
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--base-url", default=os.getenv("BASE_URL", "http://localhost:8080")
    )
    ap.add_argument("--skip-rtsp", action="store_true", help="skip worker/video phase")
    ap.add_argument(
        "--health-timeout", type=int, default=int(os.getenv("HEALTH_TIMEOUT", "240"))
    )
    ap.add_argument("--camera-mode", choices=["file", "rtsp"], default=None)
    args = ap.parse_args()
    base = args.base_url.rstrip("/")
    manifest_p = DEMO / "manifest.json"
    if not manifest_p.exists():
        print("data/demo missing: run scripts/demo/prepare_data.py first")
        return 2
    manifest = json.loads(manifest_p.read_text())
    started = datetime.now(UTC)

    if not wait_health(base, args.health_timeout):
        return 1
    os.environ.setdefault("ALLOW_DEMO_SEED", "true")
    admin, cams = seed.run(base, args.camera_mode)
    rc = bulk_enroll(base, admin.token or "")
    check("enrollment: bulk import ran", rc in (0, 1), f"rc={rc}")
    persons = admin.get("/persons", params={"limit": 200})
    have = {p["person_code"]: p for p in persons["items"]}
    missing = [
        p["person_code"] for p in manifest["persons"] if p["person_code"] not in have
    ]
    check("enrollment: all demo persons listed with images",
          not missing and all(have[p["person_code"]]["image_count"] >= 1 for p in manifest["persons"]),
          f"missing={missing}")  # fmt: skip

    op = seed.Api(base)
    op.login("demo_operator", seed.demo_password())
    mobile_phase(op, manifest)
    if not args.skip_rtsp:
        rtsp_phase(op, manifest, cams, started)
    timeline_phase(op, manifest)

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n== SUMMARY: {len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed ==")
    for n, ok, d in failed:
        print(f"   FAILED: {n} {d}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
