# Research notes (verified 2026-12-22)

Sources: PyPI JSON API, npm registry, Docker Hub / GHCR APIs, `docker manifest inspect`, GitHub API/READMEs. Items marked (UNVERIFIED) could not be confirmed.

## 1. Infra images (pin these)

| Service | Image:tag | Notes |
|---|---|---|
| CompreFace | `exadel/compreface-{postgres-db,admin,api,fe,core}:1.2.0` (core variants: `1.2.0-facenet` default, `-mobilenet`, `-arcface-r100`, plus `-gpu`) | Latest release v1.2.0 (2023-08-22), Apache-2.0, project is quiet but stable. **amd64 only** (no arm64 manifest); needs x86 with AVX. Official `.env`: `registry=exadel/`, versions 1.2.0, `compreface_api_java_options=-Xmx4g`, `uwsgi_processes=2`, `max_detect_size=640`, `save_images_to_db=true`. On an 8 GB VPS set api `-Xmx1g` (or 2g); budget ~3-4 GB total for the CompreFace stack (RAM figure from official compose heap defaults; no published minimum found). Own Postgres (`compreface-postgres-db`) - keep separate from app Postgres. UI on container port 80 (compose maps 8000). Core healthcheck: `curl http://localhost:3000/healthcheck`. |
| PostgreSQL | `postgres:16.16-alpine` (also `16.16-bookworm`) | multi-arch |
| Redis | `redis:7.4.12-alpine` | multi-arch (7.4 line chosen; RQ 3 works with it) |
| Object store | **MinIO problem**: `github.com/minio/minio` is ARCHIVED ("no longer maintained"); `minio/minio` on Docker Hub is gone and `quay.io/minio/minio` is not anonymously pullable. | Recommended default: `bitnamilegacy/minio:2025.7.23` (amd64+arm64, pullable, frozen/unpatched, same MinIO binary; AGPLv3). Env `MINIO_ROOT_USER/MINIO_ROOT_PASSWORD`, data dir `/bitnami/minio/data`, API 9000, console 9001 (verify entrypoint on first run). Alternatives verified pullable: `rustfs/rustfs:1.1.0` (Apache-2.0, S3-compatible, amd64+arm64, young project), `cgr.dev/chainguard/minio:latest`, `chrislusf/seaweedfs`. **Code must use generic S3 (boto3 or minio-py via endpoint env), so the store is swappable.** MinIO is never exposed publicly. Document the unmaintained-upstream risk in risk-and-privacy.md. |
| Caddy | `caddy:2.11.9-alpine` (check alpine tag exists; `caddy:2.11.9` confirmed) | |
| mediamtx | `bluenviron/mediamtx:1.23.0` (and `1.23.0-ffmpeg` variant that can run ffmpeg publishers) | multi-arch incl. arm64. RTSP on 8554. Mock camera: `ffmpeg -re -stream_loop -1 -i sample.mp4 -c copy -f rtsp rtsp://mediamtx:8554/cam1` (or `runOnInit` in the -ffmpeg image). |
| Python base | `python:3.12-slim-bookworm` (also `3.12-slim-trixie`) | headless OpenCV needs `libglib2.0-0`; ffmpeg via apt if needed |
| Node base | `node:26.15-alpine3.25` (Node 26 "Lithium" is current LTS; `lts-alpine` also valid) | Next 16 needs node >=20.9 |

## 2. Python packages (3.12) - pinned latest stable

fastapi==0.168.4, uvicorn[standard]==0.58.0, gunicorn==27.0.1, sqlalchemy==2.1.10, alembic==1.20.1, psycopg[binary]==3.3.10 (v3; URL `postgresql+psycopg://`), pydantic==2.14.4, pydantic-settings==2.16.4, rq==3.1.0, redis==8.2.1, opencv-python-headless==**4.14.0.94**, numpy==2.5.5, boto3==1.45.6 (or minio==7.2.20), structlog==26.1.0, prometheus-client==0.27.0, PyJWT==2.15.1, argon2-cffi==25.1.0, slowapi==0.1.10, httpx==0.29.0, respx==0.23.1, pytest==9.2.0, pytest-asyncio==1.5.0, python-multipart==0.0.37, pillow==13.0.0, fakeredis==2.42.0, supervision==0.34.1 (optional, tracking).

Decisions / gotchas:
- **OpenCV: pin 4.14.0.94, NOT 5.x.** PyPI latest is 5.1.0.95 (OpenCV 5 changes DNN engine; the zoo's 2023mar YuNet has static dims). Verified locally in a uv 3.12 venv: `cv2.FaceDetectorYN.create(yunet_2023mar)` and `cv2.FaceRecognizerSF.create(sface_2021dec)` both load on 4.14.0 arm64.
- **Passwords: use argon2-cffi (or `bcrypt` directly), avoid passlib** - passlib has historically broken with bcrypt>=4.1 (`__about__` attr error / 72-byte checks); bcrypt 5 raises on >72-byte passwords. PyJWT, not python-jose (jose is poorly maintained, crypto-backend baggage).
- SQLAlchemy 2.1 / psycopg3: use sync engine (simple); RQ is sync anyway.
- pydantic-settings and numpy 2.5 require Python >=3.11/3.12 - fine on 3.12. Do not use Python 3.15 host.
- slowapi works with FastAPI; with multiple gunicorn workers use Redis storage (`storage_uri=redis://...`).
- Always `uv venv --python 3.12` and `uv pip install`.

## 3. Models and licenses

OpenCV Zoo (repo license Apache-2.0; YuNet dir MIT; SFace dir Apache-2.0). **Files are Git LFS: `raw.githubusercontent.com` returns a ~131-byte pointer. Use `https://github.com/opencv/opencv_zoo/raw/main/models/<dir>/<file>` with `curl -L`** (verified).

| File | URL | Size | SHA256 |
|---|---|---|---|
| face_detection_yunet_2023mar.onnx (use this with OpenCV 4.x) | https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx | 232,589 B | 8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4 |
| face_detection_yunet_2026may.onnx (dynamic shape, for OpenCV 5 only) | .../face_detection_yunet_2026may.onnx | 229,738 B | ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0 |
| face_recognition_sface_2021dec.onnx | https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx | 38,696,353 B (~37 MB) | 0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79 |

Usage: `cv2.FaceDetectorYN.create(path,"",(w,h),score_thr=0.7,nms=0.3,top_k=5000)`, `setInputSize((w,h))` per frame, `detect(img)` -> rows [x,y,w,h,5 landmarks(10),score]; `cv2.FaceRecognizerSF.create(path,"")`, `alignCrop(img,row)` -> `feature(aligned)` (128-D float32); `match(f1,f2,cv2.FaceRecognizerSF_FR_COSINE)`.
- SFace official decision thresholds: **cosine >= 0.363** same identity; norm-L2 <= 1.128. Store L2-normalised embeddings, search with numpy dot product (cosine).
- Suggested engine calibration (HEURISTIC, tune on LFW): `confidence = clip(0.80 + (cos - 0.363), 0, 1)` so cos 0.363 maps to the 0.80 MATCH_THRESHOLD; UNKNOWN_THRESHOLD ~0.60 (cos ~0.163). Engines must return a normalised 0..1 confidence; document the mapping. SFace is weaker than ArcFace-class models; for review, keep needs_review band wide.
- Quality filter defaults: MIN_FACE_SIZE 80 px (box min side), Laplacian variance blur threshold ~60-100 on the face crop (tune), YuNet score >= 0.7.
- **CompreFace API** (header `x-api-key`; separate keys per service): `POST /api/v1/recognition/subjects` {"subject":name}; `POST /api/v1/recognition/faces?subject=X&det_prob_threshold=` (multipart `file`, returns image_id); `GET/DELETE /api/v1/recognition/faces[/id]`; `POST /api/v1/recognition/recognize?limit=&prediction_count=&det_prob_threshold=&face_plugins=` returns `result[].box{x_min,y_min,x_max,y_max,probability}`, `subjects[{subject,similarity}]`. Similarity ~0..1; CompreFace says >0.5 mostly correct, higher for high-security (0.80 default fits). Max image 5 MB. Creating API keys needs the admin UI/API (user + application + service) - bootstrap must automate via the admin REST API (`/admin/...`) or document a one-time manual step.
- **Licenses**: CompreFace code Apache-2.0. Default `facenet` and `mobilenet` cores are the safe options; **`arcface-r100` pulls InsightFace models whose pretrained weights/training data are "non-commercial research only"** (InsightFace code is MIT, but models/data are NC; buffalo_l etc. now require contacting recognition-oss-pack@insightface.ai for licensing). Do not ship InsightFace weights as default; consented campus use may still be commercial in effect - get legal review. FaceNet-class weights trained on VGGFace2/CASIA also have dataset-terms caveats (UNVERIFIED in detail) - flag in risk-and-privacy.md.

## 4. Frontend / mobile

- Next.js **16.5.3** (App Router; engines node>=20.9; React 19.3.1 peer ok), Tailwind **4.3.5** with `@tailwindcss/postcss@4.3.5` (CSS-first: `@import "tailwindcss";`, no tailwind.config needed), eslint-config-next 16.5.3. **Pin TypeScript ~5.9.3** (npm latest is 7.1.2 - the native-port major; avoid with Next/Expo toolchains). Use `output: "standalone"` for Docker. `NEXT_PUBLIC_*` is build-time; prefer same-origin `/api` through Caddy so no per-env rebuild.
- Expo: `expo@58.1.4` (SDK 58, `latest`), react 19.3.x, react-native 0.89.1, expo-camera 58.0.15, expo-image-picker 58.0.10, expo-location 58.0.24, expo-file-system 58.0.18. Create with `npx create-expo-app@latest`; then always `npx expo install <pkg>` to get SDK-matched versions.
- expo-camera API: `import { CameraView, useCameraPermissions } from 'expo-camera'`; `<CameraView ref facing="front|back" />`; `const photo = await ref.current.takePictureAsync({quality:0.7, skipProcessing:false})` -> `{uri,width,height}`. Upload with `FormData` append `{uri,name:'frame.jpg',type:'image/jpeg'}` via `fetch` (RN FormData file object).
- No device needed to verify: `npx tsc --noEmit`, `npx expo-doctor`, `npx expo export --platform web` (needs react-native-web, @expo/metro-runtime) or `npx expo export --platform ios` (bundle only). Camera itself cannot be exercised without a device/simulator - label as such. Expo Go on a phone needs HTTPS or LAN-reachable backend URL (set `EXPO_PUBLIC_API_URL`).
- PWA /capture page: `navigator.mediaDevices.getUserMedia` requires HTTPS (or localhost) - fallback `<input type=file accept="image/*" capture="environment">`.

## 5. Market scan (adopt?)

| Tool | Gives us | License | Adopt |
|---|---|---|---|
| bluenviron/mediamtx | RTSP server for mock cameras / relay | MIT | YES (mock cams, dev) |
| roboflow/supervision (0.34.1) | ByteTrack, detections utils | MIT | LATER - MVP uses simple IoU/centroid tracker + (person, camera) dedup window; ByteTrack for face tracks adds a dependency for little gain |
| OpenCV YuNet+SFace | detection+embeddings, tiny CPU cost | MIT / Apache-2.0 | YES (local engine) |
| CompreFace | REST 1:N, UI, Apache-2.0 | Apache-2.0 | YES (prod engine) |
| InsightFace | strong ArcFace/RetinaFace | code MIT, **models NC** | NO for default; reference only |
| DeepFace | wrapper over many models, easy verify | MIT (models vary) | NO (heavy TF dependency); reference |
| facenet-pytorch | MTCNN + InceptionResnetV1 | MIT | NO (torch ~GBs; disk tight); reference |
| Frigate NVR | approach: go2rtc restream, low-res substream for detection, per-camera ffmpeg process, motion gating | MIT | pattern only: decode the low-res substream, sample frames, gate on motion; do not adopt product |
| Face quality assessment (SER-FIQ, MagFace, CR-FIQA) | learned quality scores | mixed/research | LATER; MVP uses size+blur+detector score+pose from landmarks |
| ffmpeg | RTSP reconnect/decode | LGPL/GPL | YES via OpenCV CAP_FFMPEG; set `OPENCV_FFMPEG_CAPTURE_OPTIONS=rtsp_transport;tcp` |
| Claude Code skills/plugins | none needed to build this; no third-party install | - | NO |

## 6. Local test dataset (testing ONLY, never production)

LFW funneled, figshare mirror: `https://ndownloader.figshare.com/files/5976015` -> `lfw-funneled.tgz`, **243,346,528 B (~232 MB)** (verified via range request). Plain LFW: `https://ndownloader.figshare.com/files/5976018`, 180,566,744 B. Original UMass host `vis-www.cs.umass.edu/lfw/` did not respond (000). Use identities with >=4 images (e.g. George_W_Bush, Colin_Powell, Tony_Blair, Donald_Rumsfeld, Gerhard_Schroeder): enroll 3, test with the rest. Research use only; do not redistribute. Disk: ~12 GB free, so extract only needed identities into `data/` (gitignored) and delete the tgz.

## 7. Risks to propagate
1. MinIO upstream archived (see above). 2. CompreFace is amd64-only and unmaintained since 2023; keep behind the engine interface. 3. OpenCV 5.x/TypeScript 7 majors are traps - pinned. 4. InsightFace non-commercial models. 5. Biometric data: consent, retention, encryption in transit (Caddy), snapshots only via auth-checked endpoint.
