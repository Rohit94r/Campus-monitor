# Set up CampusFace on a new machine

Needs: git, Docker with Compose v2, >= 15 GB free disk, >= 8 GB RAM. CPU only (no GPU services are shipped).

```bash
git clone https://github.com/Rohit94r/Campus-monitor.git
cd Campus-monitor
scripts/setup.sh --check-only   # verify prerequisites, changes nothing
scripts/setup.sh                # env + models + start + wait for health
```

Flags: `--dev` (adds mediamtx + mock streamer), `--compreface` (x86_64 only), `--no-start`, `--install-docker` (Ubuntu/Debian, asks before using sudo). Re-running is safe.
Admin username is `admin`; the generated password is in `.env` (`grep ADMIN_BOOTSTRAP_PASSWORD .env`) and must be changed at first login.

## Linux (Ubuntu/Debian, x86_64 or arm64)
1. `sudo apt-get update && sudo apt-get install -y git curl make`
2. Docker: `scripts/setup.sh --install-docker` (official get.docker.com; prompts, uses sudo), then log out/in so the `docker` group applies.
3. `scripts/setup.sh`

## macOS
1. `xcode-select --install`
2. `brew install --cask docker` and open Docker Desktop once (or Colima: `brew install colima docker docker-compose && colima start --cpu 4 --memory 8`).
3. `scripts/setup.sh`. On Apple Silicon use the default engine (opencv_sface).

## Windows (WSL2 + Docker Desktop)
See `scripts/setup-windows.md`. Run everything inside the WSL2 Ubuntu shell, with the repo cloned in the Linux filesystem (`~/`), not `/mnt/c`.

## Test with 1 student (phone + webcam as CCTV)
1. Open `http://localhost:8080/login`, sign in as admin, change the password.
2. Phone on the same Wi-Fi: open `http://<LAN-IP>:8080/login` and `/capture` (the script prints the URLs). Browsers only allow camera access on HTTPS or localhost; if the capture page cannot open the camera, use a tunnel/HTTPS or the enrollment upload.
3. Create one student (yourself), record consent, enroll with a few photos.
4. Webcam as RTSP: `make up-dev` (mediamtx publishes RTSP on `127.0.0.1:8554`). Publish the laptop camera:
   - macOS: `ffmpeg -f avfoundation -framerate 15 -video_size 640x480 -i "0" -c:v libx264 -preset ultrafast -tune zerolatency -f rtsp -rtsp_transport tcp rtsp://localhost:8554/webcam`
   - Linux: `ffmpeg -f v4l2 -i /dev/video0 -c:v libx264 -preset ultrafast -tune zerolatency -f rtsp -rtsp_transport tcp rtsp://localhost:8554/webcam`
5. Add a camera in the dashboard with RTSP URL `rtsp://mediamtx:8554/webcam` (worker runs inside Docker, so use the service name). Walk in front of the webcam and check attendance.
6. Automated check instead: `make demo`.

## Troubleshooting
- **Port busy** (8080/3000/8000): find with `lsof -i :8080`; stop it, or set `GATEWAY_HTTP_PORT` in `.env` and re-run `make up`.
- **Phone cannot reach the page**: Wi-Fi "client isolation" (common on campus/guest networks). Use a phone hotspot with the computer joined to it, then use the new LAN IP. Also check the OS firewall allows 8080.
- **Disk full / build fails**: `docker system prune -af` (removes unused images), keep >= 15 GB free. Docker Desktop: raise the disk image limit in Settings.
- **Docker daemon not reachable**: start Docker Desktop/Colima; Linux: `sudo systemctl start docker` and add your user to the `docker` group.
- **Apple Silicon + CompreFace**: images are amd64-only and run under emulation, very slow and memory hungry. Stay on opencv_sface.
- **Health timeout**: `make ps`, `make logs SERVICE=backend`; first build can take 10+ minutes.
- **GPU**: not used; CPU mode only. See `docs/known-limitations.md`.
