#!/usr/bin/env python3
"""Build LOCAL TEST data from the public LFW (funneled) benchmark.

LFW is a research benchmark used ONLY as stand-in test data. It must never be used in production.
Creates (all under data/demo, gitignored):
  enrollment/students/<code>_<Name>/*.jpg     (3 images each)
  enrollment/teachers/<code>_<Name>/*.jpg
  probes/known/<code>__<n>.jpg                (held-out images of enrolled people)
  probes/unknown/<Name>__<n>.jpg              (people NOT enrolled)
  videos/cam1.mp4, cam2.mp4                   (1280x720 H.264 slideshows; copied to data/mock-videos)
  manifest.json                               (ground truth used by run_demo.py)

Usage: apps/backend/.venv/bin/python scripts/demo/prepare_data.py [--force] [--keep-archive]
Requires: ffmpeg, Pillow, curl.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "data" / "demo"
URL = "https://ndownloader.figshare.com/files/5976015"  # lfw-funneled.tgz (~232 MB)
ARCHIVE = DEMO / "_dl" / "lfw.tgz"

# (code, LFW identity dir, role, folder-kind)
KNOWN = [
    ("S1001", "Colin_Powell", "students"),
    ("S1002", "Tony_Blair", "students"),
    ("S1003", "Gerhard_Schroeder", "students"),
    ("S1004", "Hugo_Chavez", "students"),
    ("T2001", "Donald_Rumsfeld", "teachers"),
    ("T2002", "Ariel_Sharon", "teachers"),
]
UNKNOWN = [
    "Jean_Chretien",
    "Gloria_Macapagal_Arroyo",
    "John_Ashcroft",
    "Jacques_Chirac",
]
ENROLL_N = 3
PROBES_PER_KNOWN = 3
PROBES_PER_UNKNOWN = 2
SLIDE_SECONDS = 3
GAP_SECONDS = 1.5

README = """# Demo test data (LOCAL TESTING ONLY)

These images come from the public **Labeled Faces in the Wild (LFW)** research benchmark
(University of Massachusetts Amherst). They are used here ONLY as stand-in test data so the
demo can run without real student photos. LFW is for non-commercial research/benchmarking;
do NOT redistribute it, do NOT commit it, and NEVER use it in production.
Production enrollment must use consented, college-provided photos only.

Regenerate: `apps/backend/.venv/bin/python scripts/demo/prepare_data.py --force`
"""


def sh(*cmd: str) -> None:
    subprocess.run(cmd, check=True)


def download() -> None:
    ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
    print(f"[prepare] downloading LFW funneled -> {ARCHIVE} (~232 MB)")
    sh("curl", "-L", "--fail", "-C", "-", "-o", str(ARCHIVE), URL)


def extract(names: list[str], dest: Path) -> dict[str, list[Path]]:
    """Extract only the needed identities; returns {identity: sorted image paths}."""
    out: dict[str, list[Path]] = {n: [] for n in names}
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(ARCHIVE, "r:gz") as tf:
        for m in tf:
            parts = m.name.split("/")
            if (
                m.isfile()
                and len(parts) == 3
                and parts[1] in out
                and parts[2].endswith(".jpg")
            ):
                tf.extract(m, dest, filter="data")
                out[parts[1]].append(dest / m.name)
    return {k: sorted(v) for k, v in out.items()}


def slide(src: Path, dst: Path) -> None:
    """Place a face image onto a 1280x720 canvas (scaled to 640 px high, centred)."""
    canvas = Image.new("RGB", (1280, 720), (60, 60, 60))
    im = Image.open(src).convert("RGB")
    scale = 640 / im.height
    im = im.resize((round(im.width * scale), 640), Image.LANCZOS)
    canvas.paste(im, ((1280 - im.width) // 2, 40))
    canvas.save(dst, quality=92)


def build_video(items: list[Path | None], out: Path, work: Path) -> None:
    """items: slide image paths; None = blank gap. Slideshow via ffmpeg concat demuxer."""
    work.mkdir(parents=True, exist_ok=True)
    gap = work / "gap.jpg"
    Image.new("RGB", (1280, 720), (60, 60, 60)).save(gap)
    lines: list[str] = []
    last = None
    for it in items:
        p = it or gap
        d = GAP_SECONDS if it is None else SLIDE_SECONDS
        lines += [f"file '{p.resolve()}'", f"duration {d}"]
        last = p
    lines.append(
        f"file '{last.resolve()}'"
    )  # concat demuxer quirk: repeat the last file
    lst = work / f"{out.stem}.txt"
    lst.write_text("\n".join(lines) + "\n")
    out.parent.mkdir(parents=True, exist_ok=True)
    sh(
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(lst),
        "-vf", "fps=10,scale=1280:720,format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-g", "10",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", str(out),
    )  # fmt: skip


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--force", action="store_true", help="rebuild even if outputs exist"
    )
    ap.add_argument("--keep-archive", action="store_true", help="keep the 232 MB tgz")
    args = ap.parse_args()

    if (DEMO / "manifest.json").exists() and not args.force:
        print("[prepare] data/demo already built (use --force to rebuild)")
        return 0
    if not ARCHIVE.exists():
        download()
    for sub in ("enrollment", "probes", "videos", "_work", "_raw"):
        shutil.rmtree(DEMO / sub, ignore_errors=True)

    names = [k[1] for k in KNOWN] + UNKNOWN
    imgs = extract(names, DEMO / "_raw")
    manifest: dict = {
        "persons": [],
        "unknown_probes": [],
        "videos": {},
        "note": "LFW test data only",
    }

    for code, ident, kind in KNOWN:
        files = imgs[ident]
        need = ENROLL_N + PROBES_PER_KNOWN
        if len(files) < need:
            sys.exit(f"{ident}: only {len(files)} images, need {need}")
        folder = DEMO / "enrollment" / kind / f"{code}_{ident}"
        folder.mkdir(parents=True)
        for i, f in enumerate(files[:ENROLL_N]):
            shutil.copy(f, folder / f"{i + 1}.jpg")
        probes = []
        pdir = DEMO / "probes" / "known"
        pdir.mkdir(parents=True, exist_ok=True)
        for i, f in enumerate(files[ENROLL_N : ENROLL_N + PROBES_PER_KNOWN]):
            dst = pdir / f"{code}__{i + 1}.jpg"
            shutil.copy(f, dst)
            probes.append(str(dst.relative_to(DEMO)))
        manifest["persons"].append(
            {"person_code": code, "name": ident.replace("_", " "), "role": kind[:-1],
             "folder": str(folder.relative_to(DEMO)), "probes": probes}
        )  # fmt: skip

    for ident in UNKNOWN:
        files = imgs[ident]
        if len(files) < PROBES_PER_UNKNOWN:
            sys.exit(f"{ident}: not enough images")
        udir = DEMO / "probes" / "unknown"
        udir.mkdir(parents=True, exist_ok=True)
        for i, f in enumerate(files[:PROBES_PER_UNKNOWN]):
            dst = udir / f"{ident}__{i + 1}.jpg"
            shutil.copy(f, dst)
            manifest["unknown_probes"].append(str(dst.relative_to(DEMO)))

    # Videos: each known person gets 2 DIFFERENT held-out images back-to-back (tests dedup),
    # separated by gaps; unknown people are interleaved.
    work = DEMO / "_work"
    work.mkdir(parents=True)
    plan = {
        "cam1": (["S1001", "S1002", "T2001"], UNKNOWN[:2]),
        "cam2": (["S1003", "S1004", "T2002"], UNKNOWN[2:]),
    }
    by_code = {p["person_code"]: p for p in manifest["persons"]}
    for cam, (codes, unk) in plan.items():
        seq: list[Path | None] = []
        ordered = []
        for i, code in enumerate(codes):
            for j, rel in enumerate(by_code[code]["probes"][:2]):
                s = work / f"{cam}_{code}_{j}.jpg"
                slide(DEMO / rel, s)
                seq.append(s)
            ordered.append(code)
            seq.append(None)
            if i < len(unk):
                u = DEMO / "probes" / "unknown" / f"{unk[i]}__1.jpg"
                s = work / f"{cam}_unk_{i}.jpg"
                slide(u, s)
                seq += [s, None]
                ordered.append(f"unknown:{unk[i]}")
        out = DEMO / "videos" / f"{cam}.mp4"
        build_video(seq, out, work)
        manifest["videos"][cam] = {
            "file": str(out.relative_to(DEMO)),
            "sequence": ordered,
        }
        # compose mounts ./data/mock-videos into backend/worker/mock-streamer
        mv = ROOT / "data" / "mock-videos"
        mv.mkdir(parents=True, exist_ok=True)
        shutil.copy(out, mv / f"{cam}.mp4")

    (DEMO / "README.md").write_text(README)
    (DEMO / "manifest.json").write_text(json.dumps(manifest, indent=2))
    shutil.rmtree(DEMO / "_raw", ignore_errors=True)
    shutil.rmtree(work, ignore_errors=True)
    if not args.keep_archive:
        ARCHIVE.unlink(missing_ok=True)
    print(
        "[prepare] done: data/demo/{enrollment,probes,videos,manifest.json}; videos copied to data/mock-videos"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
