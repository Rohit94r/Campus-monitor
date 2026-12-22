# CampusFace mobile sample (Expo SDK 58, TypeScript)

Capture a photo (or pick one), upload it to `POST /api/v1/recognize` with `source=mobile_camera` and a selected camera/location, and see the per-result name, role, confidence and status badge (Identified / Unknown / Needs review). Authorized, consented campus use only; an operator or admin account is required.

Screens: Settings/Login (server URL + username/password; JWT stored in expo-secure-store), Capture (CameraView front/back or photo library, camera/location chips from `GET /api/v1/cameras`, or a free-text location), Result (status badge, confidence %, captured photo + stored snapshot fetched with the Bearer token), Recent (session-only in-memory list; nothing biometric is persisted on the phone besides the token).

## Run

```bash
cd apps/mobile
npm install
cp .env.example .env     # optional: EXPO_PUBLIC_API_BASE_URL pre-fills the server field
npx expo start           # scan the QR with Expo Go (same Wi-Fi), or press i / a for a simulator
```

- LAN dev: server URL `http://<laptop-LAN-IP>:8080` (the Caddy/backend port of your compose stack). Expo Go permits cleartext HTTP; the app warns on `http://`.
- VPS: server URL `https://your-domain`. Release builds block plain HTTP on Android and iOS (ATS), so use HTTPS in production.
- Dev-server phone and laptop must be on the same network, or use `npx expo start --tunnel`.
- No phone: the PWA capture page at `/capture` in the web dashboard is the fallback (getUserMedia needs HTTPS or localhost).
- Web preview of this app: `npx expo start --web` (camera preview works on localhost/HTTPS; token falls back to sessionStorage; web only for dev).

## Verification status

| Check | Result |
|---|---|
| `npx tsc --noEmit` (`npm run typecheck`) | passes |
| `npm test` (node:test on URL/confidence/status helpers) | passes |
| `npx expo-doctor` | passes |
| `npx expo export --platform android` / `--platform web` | bundles |
| Camera capture, permissions prompts, secure-store, snapshot image headers | NOT exercised: need a physical device or simulator (Expo Go) |
| End-to-end against a live backend | done by the integrate/QA phase, not here |

## API usage and errors

Uses `POST /auth/login`, `GET /auth/me`, `GET /cameras`, `POST /recognize` (multipart `image`, `source`, `camera_id` or `location`) and `GET /snapshots/{sighting_id}` (Authorization header). Handles 401 (signs out), 403 (role), 422 `NO_FACE_DETECTED|FACE_TOO_SMALL|FACE_TOO_BLURRY`, 429, network errors and a 30 s upload timeout with readable messages. Multiple faces: the largest is used and a warning is shown.

## Building installable apps

`npx expo prebuild` or EAS Build (`eas build`) with bundle id `edu.campus.campusface`. Not set up here (needs an Expo account and signing).
