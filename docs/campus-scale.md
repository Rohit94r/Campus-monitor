# Campus rollout and scaling guide

Practical guidance for taking the consented-attendance MVP from one student to a campus. Numbers are planning estimates; validate in a pilot.

## 1. Camera placement for face recognition

- Put cameras at chokepoints: gates, building entrances, corridors, stair landings, classroom doors. People walk toward the lens there, one at a time.
- Mount height 2.2-2.7 m, tilted down 10-20 degrees. Higher or steeper angles give top-of-head views that fail recognition.
- Minimum face size: about 80-100 px face width (roughly 60+ px inter-eye distance) at the sampled frame. Below that, accuracy drops sharply.
- Lens: for a 1080p sensor, a 2.8 mm lens covers ~4 m wide at 3 m (too wide for faces beyond ~3 m); use 4-6 mm for doors/corridors and 8-12 mm varifocal for wider gates. Compute: face width px = 1920 * 0.16 m / scene width m at the subject distance (0.16 m = face width); target >= 90 px, so scene width <= ~3.4 m.
- Resolution: 1080p minimum, H.264, 15-25 fps. Higher bitrate beats higher resolution if the link is starved.
- Lighting: avoid backlight (doors facing sun); enable WDR/HLC, fixed shutter ~1/100 s to limit motion blur, add even front lighting at night.
- Wide ground/field/parking cameras cannot identify faces (faces are 10-30 px). Use them for presence/occupancy only, never for identification.

## 2. Camera categories / zones

| Category | Examples | Use |
|---|---|---|
| Identify | gates, entrances, classroom doors | face recognition + attendance |
| Presence | corridors (wide), canteen, ground | counts / no identification |
| Excluded | restrooms, hostels rooms, staff rooms, outside campus | not connected |

## 3. Perimeter and outside-campus policy

- Only cover college property, with visible signage stating CCTV and face recognition use.
- Cameras that see public roads or neighbouring property must NOT be used for identification.
- **Discard-unknowns policy (implemented).** Each camera has `unknown_policy` = `store` (default) or `discard`, plus a `zone` (gate, entrance, corridor, classroom, common, perimeter, other). Set `unknown_policy=discard` on perimeter cameras (admin only: dashboard Cameras > Edit, or `PATCH /cameras/{id}` with `{"unknown_policy":"discard"}`; every change is audit-logged as `camera.policy_change`). For a `discard` camera, when the decision is `unknown` or `needs_review` (best match below MATCH_THRESHOLD) the backend stores nothing about the face: no snapshot object, no full frame, no sighting row, no raw recognition event. It only increments the Prometheus counter `faces_discarded_total{camera_id}` and the API answers `status: "discarded"`, `discarded: true`, `sighting_id: null`. Faces identified at or above MATCH_THRESHOLD as an enrolled, consenting person are still logged normally. It applies to both the worker ingest path (`/internal/recognize-crop`) and mobile `POST /recognize` when such a camera is selected. Note the face crop is still sent from the worker to the backend and held in memory for matching, but is never persisted.
- Roadmap (not implemented): multi-frame voting (confirm an identity across several frames before logging) to further cut false matches.
- India DPDP Act 2023: obtain free, specific, informed consent; use data only for the stated purpose (attendance/safety); allow withdrawal and deletion; minimise retention. Get the institution's legal sign-off before going beyond the pilot. This guide is not legal advice.

## 4. Capacity planning

- CPU-only cost scales with cameras x FRAME_SAMPLE_RATE (default 2 fps/camera). Rough cost per analysed frame: 0.1-0.6 CPU-seconds depending on engine. 8 cameras at 2 fps with InsightFace on CPU already needs ~8 cores.
- Bandwidth: a 1080p H.264 stream is 2-4 Mbps. 20 cameras = 40-80 Mbps sustained. Do not push this over a campus internet uplink to a VPS.
- Recommended for more than a few cameras: run apps/worker on an on-campus edge server with an NVIDIA GPU. Only events (JSON + face crops, well under 1 Mbps in total) go to the VPS.

### Running the worker on an edge box

The worker talks to the backend over HTTP with a service token, so it can live anywhere:

```bash
# on the edge server (docker compose or bare python)
export BACKEND_URL=https://your-vps-domain.example   # HTTPS only
export SERVICE_TOKEN=<same value as the VPS backend SERVICE_TOKEN>
export FRAME_SAMPLE_RATE=2
# start only the worker; cameras are reachable on the campus LAN
```

Keep the VPS running backend, frontend, database. Keep the token secret, rotate it periodically, and restrict /api/v1/internal/* by firewall to the campus egress IP where possible.

### Sizing tool

`python3 scripts/ops/sizing.py --help` (estimates only; edit the constants at the top to match your measurements).

Example runs:

```
$ python3 scripts/ops/sizing.py --cameras 1 --fps 2 --engine opencv_sface
ESTIMATES ONLY - validate with a real pilot
Input: 1 cams, 2.0 fps, 1080p, engine=opencv_sface, mode=CPU only
Analysed frames/sec total : 2.0
Estimated CPU cores       : 1.4
Estimated RAM             : 1.1 GB
Camera->worker bandwidth  : 3.0 Mbps (LAN; do NOT send raw video over the internet)
Worker->VPS uplink (edge) : 0.02 Mbps (events only)
If worker is on the VPS   : 3.0 Mbps sustained uplink from campus
Recommendation            : laptop / single VPS (4 vCPU) is enough
Assumptions: CPU-s/frame=0.12, GPU fps=300, bitrate=3.0, 150 MB RAM/cam

$ python3 scripts/ops/sizing.py --cameras 8 --fps 2 --resolution 1080p --engine insightface
ESTIMATES ONLY - validate with a real pilot
Input: 8 cams, 2.0 fps, 1080p, engine=insightface, mode=CPU only
Analysed frames/sec total : 16.0
Estimated CPU cores       : 7.8
Estimated RAM             : 3.2 GB
Camera->worker bandwidth  : 24.0 Mbps (LAN; do NOT send raw video over the internet)
Worker->VPS uplink (edge) : 0.16 Mbps (events only)
If worker is on the VPS   : 24.0 Mbps sustained uplink from campus
Recommendation            : dedicated 8-core on-campus box or large VPS; consider GPU
Assumptions: CPU-s/frame=0.35, GPU fps=120, bitrate=3.0, 150 MB RAM/cam

$ python3 scripts/ops/sizing.py --cameras 40 --fps 3 --engine compreface --gpu
ESTIMATES ONLY - validate with a real pilot
Input: 40 cams, 3.0 fps, 1080p, engine=compreface, mode=GPU (~2.00 x mid-range GPU)
Analysed frames/sec total : 120.0
Estimated CPU cores       : 8.0
Estimated RAM             : 9.9 GB
Camera->worker bandwidth  : 120.0 Mbps (LAN; do NOT send raw video over the internet)
Worker->VPS uplink (edge) : 0.80 Mbps (events only)
If worker is on the VPS   : 120.0 Mbps sustained uplink from campus
Recommendation            : on-campus EDGE server with NVIDIA GPU running apps/worker; send only events to VPS
Assumptions: CPU-s/frame=0.6, GPU fps=60, bitrate=3.0, 150 MB RAM/cam

```

## 5. Accuracy roadmap

1. Enrollment quality: 3-5 photos per person (frontal, slight left/right, with/without glasses), good light, no filters.
2. Multi-frame voting per track: require N matching frames (for example 3 of 5) before confirming an identity.
3. Threshold calibration: run 2-3 days on real campus data, review matches and misses in the review queue, then pick the threshold at your acceptable false-accept rate.
4. Stronger models: CompreFace (arcface-r100) or InsightFace (buffalo_l / antelopev2). License caveat: InsightFace pretrained models are for non-commercial research use unless you obtain a commercial licence; check the CompreFace and model licences before deployment.

## 6. Pilot plan

1. One student: enroll, walk past one camera, verify detect, match, attendance, audit log, deletion.
2. One class (30-60 students, one door camera): measure false matches, misses, and student feedback for 1-2 weeks.
3. One building (entrances plus corridors): test capacity on the sizing tool, move the worker to an edge box if CPU-bound.
4. Review results with legal/administration before any wider rollout.
