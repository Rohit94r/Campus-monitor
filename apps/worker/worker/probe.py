"""`python -m worker.probe <rtsp_url_or_file> [--seconds N] [--save-crops DIR]`

Opens a stream, runs the detector + quality filter on sampled frames and prints one JSON
line per frame with faces. Does not contact the backend or Redis.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

import cv2

from .capture import is_file_source, open_capture, redact
from .config import load_settings
from .detector import FaceDetector, ensure_model
from .pipeline import crop_with_margin
from .quality import QualityParams, assess


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="worker.probe")
    ap.add_argument("source")
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument("--rate", type=float, default=None, help="frames/sec to analyse")
    ap.add_argument("--save-crops", default=None)
    a = ap.parse_args(argv)
    s = load_settings()
    rate = a.rate or s.frame_sample_rate
    det = FaceDetector(ensure_model(s.yunet_model_path), s.yunet_score_threshold, s.detect_max_side)
    params = QualityParams(s.min_face_size, s.blur_threshold, s.max_yaw_proxy)
    cap = open_capture(a.source, s)
    if not cap.isOpened():
        print(json.dumps({"error": "cannot open", "source": redact(a.source)}))
        return 2
    if a.save_crops:
        os.makedirs(a.save_crops, exist_ok=True)
    t0 = time.monotonic()
    next_t = 0.0
    nframes = nfaces = nok = 0
    native = cap.get(cv2.CAP_PROP_FPS) or 25.0
    while time.monotonic() - t0 < a.seconds:
        if not cap.grab():
            if is_file_source(a.source):
                break
            continue
        el = time.monotonic() - t0
        if is_file_source(a.source):
            time.sleep(1.0 / native)
        if el < next_t:
            continue
        next_t = el + 1.0 / rate
        ok, frame = cap.retrieve()
        if not ok:
            continue
        nframes += 1
        faces = []
        for i, f in enumerate(det.detect(frame)):
            q = assess(crop_with_margin(frame, f.bbox, 0.0), f.w, f.h, f.score, f.landmarks, params)
            nfaces += 1
            nok += int(q.ok)
            faces.append(
                {
                    "bbox": [round(v, 1) for v in f.bbox],
                    "det_score": round(f.score, 3),
                    "ok": q.ok,
                    "reject": q.reason,
                    "blur": round(q.blur, 1),
                    "size": q.face_size,
                    "yaw_proxy": round(q.yaw_proxy, 2),
                }
            )
            if a.save_crops:
                cv2.imwrite(
                    os.path.join(a.save_crops, f"f{nframes:04d}_{i}.jpg"),
                    crop_with_margin(frame, f.bbox, s.crop_margin),
                )
        print(json.dumps({"t": round(el, 2), "frame": nframes, "faces": faces}))
    cap.release()
    print(json.dumps({"summary": {"frames": nframes, "faces": nfaces, "quality_ok": nok}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
