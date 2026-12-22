#!/usr/bin/env python3
"""Rough campus capacity estimator (stdlib only). ALL NUMBERS ARE ESTIMATES.

Replace the constants below with values measured on your hardware.
"""
import argparse

# Assumed CPU-seconds per analysed frame (detect + align + embed), at 720p-ish detector input.
CPU_SEC_PER_FRAME = {"opencv_sface": 0.12, "insightface": 0.35, "compreface": 0.60}
# Assumed GPU throughput (analysed frames/sec) per GPU class, per engine.
GPU_FPS = {"opencv_sface": 300, "insightface": 120, "compreface": 60}
BITRATE_MBPS = {"720p": 1.5, "1080p": 3.0, "4k": 8.0}
RAM_BASE_GB = {"opencv_sface": 1.0, "insightface": 2.0, "compreface": 4.0}
RAM_PER_CAM_MB = 150  # decoder + buffers per camera (assumed)
EVENT_KBPS_PER_CAM = 20  # event JSON + face crops uplink to VPS (assumed)


def main():
    p = argparse.ArgumentParser(description="Estimate CPU/RAM/bandwidth for N cameras (estimates only).")
    p.add_argument("--cameras", type=int, required=True)
    p.add_argument("--fps", type=float, default=2, help="analysed frames/sec per camera (FRAME_SAMPLE_RATE)")
    p.add_argument("--resolution", choices=BITRATE_MBPS, default="1080p")
    p.add_argument("--engine", choices=CPU_SEC_PER_FRAME, default="opencv_sface",
                   help="opencv_sface and compreface are implemented engines; insightface is a planned GPU upgrade path")
    p.add_argument("--gpu", action="store_true", help="an NVIDIA GPU is available")
    a = p.parse_args()

    fps_total = a.cameras * a.fps
    if a.gpu:
        gpus = fps_total / GPU_FPS[a.engine]
        cores = 2 + a.cameras * 0.15  # decode + glue only
        mode = f"GPU (~{gpus:.2f} x mid-range GPU)"
    else:
        cores = fps_total * CPU_SEC_PER_FRAME[a.engine] + a.cameras * 0.15 + 1
        mode = "CPU only"
    ram = RAM_BASE_GB[a.engine] + a.cameras * RAM_PER_CAM_MB / 1024
    ingest = a.cameras * BITRATE_MBPS[a.resolution]
    uplink_edge = a.cameras * EVENT_KBPS_PER_CAM / 1000

    if a.cameras <= 2 and not a.gpu and cores <= 6:
        rec = "laptop / single VPS (4 vCPU) is enough"
    elif not a.gpu and cores <= 8:
        rec = "dedicated 8-core on-campus box or large VPS; consider GPU"
    else:
        rec = "on-campus EDGE server with NVIDIA GPU running apps/worker; send only events to VPS"

    print("ESTIMATES ONLY - validate with a real pilot")
    print(f"Input: {a.cameras} cams, {a.fps} fps, {a.resolution}, engine={a.engine}, mode={mode}")
    print(f"Analysed frames/sec total : {fps_total:.1f}")
    print(f"Estimated CPU cores       : {cores:.1f}")
    print(f"Estimated RAM             : {ram:.1f} GB")
    print(f"Camera->worker bandwidth  : {ingest:.1f} Mbps (LAN; do NOT send raw video over the internet)")
    print(f"Worker->VPS uplink (edge) : {uplink_edge:.2f} Mbps (events only)")
    print(f"If worker is on the VPS   : {ingest:.1f} Mbps sustained uplink from campus")
    print(f"Recommendation            : {rec}")
    print("Assumptions: CPU-s/frame=%s, GPU fps=%s, bitrate=%s, %d MB RAM/cam"
          % (CPU_SEC_PER_FRAME[a.engine], GPU_FPS[a.engine], BITRATE_MBPS[a.resolution], RAM_PER_CAM_MB))


if __name__ == "__main__":
    main()
