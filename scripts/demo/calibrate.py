#!/usr/bin/env python3
"""Threshold calibration report: genuine vs impostor score distributions.

Replays the held-out probes of data/demo/manifest.json (or your own folder layout, see --manifest)
through POST /recognize and reports the top-1 normalized confidence for
  * genuine probes  (person is enrolled)   -> should be >= MATCH_THRESHOLD
  * impostor probes (person NOT enrolled)  -> should be <  MATCH_THRESHOLD
then suggests MATCH/UNKNOWN thresholds for the ACTIVE engine. Re-run it on your real enrollment photos
plus a few held-out photos per person before trusting automatic identification; the 18-genuine /
8-impostor LFW stand-in set is far too small to set production thresholds (see docs/known-limitations.md).

  apps/backend/.venv/bin/python scripts/demo/calibrate.py [--base-url http://localhost:8080]
Writes sightings with location "Calibration" (reject them in the review queue afterwards).
"""

from __future__ import annotations

import argparse
import json
import os
import statistics as st
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import seed  # noqa: E402


def top1(api: seed.Api, path: Path) -> tuple[str | None, float | None]:
    r = api.send(
        "POST",
        f"{api.base}/api/v1/recognize",
        headers=api._h(),
        files_factory=lambda: {"image": (path.name, path.read_bytes(), "image/jpeg")},
        data={"location": "Calibration", "source": "mobile_camera"},
    )
    if r.status_code != 200:
        return None, None
    body = r.json()
    cands = body.get("candidates") or []
    if cands:
        return cands[0].get("person_code"), float(cands[0].get("confidence", 0))
    p = body.get("person") or {}
    return p.get("person_code"), body.get("confidence")


def summary(name: str, xs: list[float]) -> None:
    if not xs:
        print(f"{name:10} n=0")
        return
    print(
        f"{name:10} n={len(xs):3} min={min(xs):.3f} p10={sorted(xs)[len(xs) // 10]:.3f} "
        f"mean={st.mean(xs):.3f} max={max(xs):.3f}"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--base-url", default=os.getenv("BASE_URL", "http://localhost:8080"))
    ap.add_argument("--manifest", default=str(ROOT / "data/demo/manifest.json"))
    args = ap.parse_args()
    mp = Path(args.manifest)
    if not mp.exists():
        print("manifest missing: run scripts/demo/prepare_data.py")
        return 2
    manifest = json.loads(mp.read_text())
    base = mp.parent
    api = seed.Api(args.base_url)
    api.login("demo_operator", seed.demo_password())

    genuine, impostor, wrong = [], [], 0
    for p in manifest["persons"]:
        for rel in p["probes"]:
            code, conf = top1(api, base / rel)
            if conf is None:
                continue
            if code == p["person_code"]:
                genuine.append(conf)
            else:
                wrong += 1
                impostor.append(conf)
    for rel in manifest["unknown_probes"]:
        _, conf = top1(api, base / rel)
        if conf is not None:
            impostor.append(conf)
    summary("genuine", genuine)
    summary("impostor", impostor)
    print(f"genuine probes whose top-1 was a different person: {wrong}")
    if genuine and impostor:
        lo, hi = min(genuine), max(impostor)
        if hi < lo:
            print(f"separable: set MATCH between {hi:.2f} and {lo:.2f} (midpoint {(hi + lo) / 2:.2f}); "
                  f"UNKNOWN about {max(hi - 0.05, 0.3):.2f}")  # fmt: skip
        else:
            print(f"NOT separable: impostor max {hi:.3f} >= genuine min {lo:.3f}. Raise MATCH to "
                  f"> {hi:.2f} and accept more needs_review, or use a stronger engine/better photos.")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
