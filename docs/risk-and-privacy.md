# risk-and-privacy.md

This system processes biometric data. It is for authorized, consented, institution-run use only. This document is a technical risk register, not legal advice; the college must obtain legal review for its jurisdiction (e.g., India DPDP Act 2023, GDPR, local campus policies).

## 1. Consent model
- Enrollment only for students/teachers who have given explicit, informed, revocable consent (written or recorded in the college's admissions/HR process) covering: purpose (campus attendance/movement logging), cameras covered, retention periods, who can access, how to withdraw.
- `persons.consent_recorded_at` and `consent_reference` capture that consent exists; the UI requires them (warning, not a hard block, for bulk import; bulk import requires `--consent-confirmed` flag / checkbox attesting the folder contains only consented persons).
- Withdrawal = admin runs delete (erasure) on the person; takes effect immediately in the engine, DB, and storage.
- Visitors / non-enrolled people: faces are detected and stored only as short-retention `unknown` crops for operator review; no template is kept, no identification attempted beyond the enrolled gallery. Signage at covered areas is required by deployment policy (documented in deployment guide).

## 2. Lawful basis and purpose limitation
Basis: consent (primary). Purpose limited to campus safety/attendance/movement logging agreed with enrolled persons. No secondary use (marketing, behavioral scoring, emotion/attribute inference). The system does not infer age, gender, emotion, or ethnicity; engine plugins that do (CompreFace age/gender plugins) are disabled (`COMPREFACE_FACE_PLUGINS` empty).

## 3. Explicit prohibited uses
The system MUST NOT be used for: covert surveillance; tracking persons who have not consented; identity-evasion/countersurveillance tooling; monitoring in private spaces (washrooms, changing rooms, hostels' private areas); tracking protest/union/political/religious activity; profiling; automated punitive decisions without human review; sharing data with third parties/law enforcement without legal process and DPO approval; deployment on public streets. The product contains no features for evading detection, spoofing, or hidden capture, and none may be added.

## 4. Access controls
- Roles: admin (users, erasure, audit, config), operator (enroll, review, recognize), viewer (read-only). Principle of least privilege; viewers cannot see unmasked RTSP URLs.
- JWT 60 min, argon2id hashes, lockout after repeated failures, rate-limited login, forced password change on bootstrap admin.
- Worker uses a service token that only works on `/internal/*`, which is not routed through the public gateway.
- MinIO and Postgres/Redis are not published; snapshots/enrollment images served only through RBAC-checked endpoints, `no-store`.
- All mutating and sensitive actions are in `audit_logs` (actor, IP, request id); audit log is admin-readable only. Views of biometric media are audited too: `snapshot.view` and `person.image.view` (repeat views of the same item by the same user within 60 s collapse into one row).
- Password policy: 10+ chars, common-password denylist, two character classes; `must_change_password` is enforced by the API (`403 PASSWORD_CHANGE_REQUIRED`); changing/resetting a password revokes older tokens. `/metrics` requires `METRICS_TOKEN` in production.
- Recommended: SSO/2FA not in MVP (STUB: next step = OIDC in front of Caddy or TOTP).

## 5. Data protection
- In transit: TLS at Caddy (HSTS); internal network isolated (compose network); mobile app requires https base URL in production.
- At rest: secrets in env/`.env` (chmod 600, never committed); VPS full-disk encryption (LUKS) recommended in deployment guide; MinIO SSE optional; backups encrypted with gpg passphrase (`BACKUP_ENCRYPT_PASSPHRASE`).
- Embeddings are biometric templates: never exposed via API or logs; stored in Postgres (`face_embeddings`) or CompreFace DB.
- Logs contain ids not images/PII; request bodies are not logged.

## 6. Retention and deletion
Defaults: snapshots 30 d, raw events 14 d, sightings 180 d, audit 365 d (env-configurable, `0`=forever; `RETENTION_RUN_HOUR_UTC` daily job; `python -m app.cli run-retention --dry-run`). Enrollment images and templates are kept while the person is active and consent stands. Graduation/departure: set `inactive` (not matched) then delete per policy.
**Right to erasure** (`DELETE /persons/{id}`, admin): engine `delete_subject` (CompreFace subject + faces / SFace embeddings), `face_embeddings`, `person_images` rows and MinIO objects, all that person's snapshots, sightings, raw events; candidate references (`top_candidates` on other sightings and `candidates` in raw event payloads) are scrubbed of the person's id/code in the same transaction; audit entry keeps only person_code + counts. Backups: erased data persists in old backups until they expire (`BACKUP_KEEP_DAYS`, default 14) - documented limitation; restore procedure must re-apply erasures (log of `person.erase` audit entries is the source).

## 7. Accuracy and false-positive risks
| Risk | Effect | Mitigation |
|---|---|---|
| CCTV angle (high mount, > 30 deg pitch/yaw) | missed or wrong matches | frontalness filter; place cameras at entrances at eye level; only recognize faces >= MIN_FACE_SIZE |
| Low light, IR/night, backlight | low confidence, false matches | blur/size filter; review band; recommend sub-stream with adequate exposure |
| Low resolution / motion blur | unreliable embeddings | Laplacian blur gate; best-of-N crop per track |
| Twins / lookalikes / relatives | confident wrong match | never act automatically; high-stakes use requires human confirm; review queue; raise MATCH_THRESHOLD |
| Masks, hats, glasses | misses or wrong matches | lower confidence -> needs_review; enroll with varied images |
| Demographic bias of models | uneven error rates | calibrate thresholds on local data; monitor review rejection rate by cohort offline; document |
| Presentation attacks (photo on phone) | spoofing | NOT mitigated (no liveness). STUB: liveness is a future step; system is not for access control |
| Gallery drift (older enrollment photos) | declining accuracy | periodic re-enrollment; 1-5 recent images |
| Duplicate identities across persons | cross-matching | enrollment duplicate warning |
Sightings are probabilistic evidence, not proof of presence. UI labels show confidence and status; `identified` is not shown as certain. Decisions affecting a person (discipline, grades) must not rely solely on this system.

## 8. Model and component licenses
- OpenCV YuNet (MIT) and SFace (Apache-2.0) via OpenCV Zoo: permissive; SFace training data (MS1M/Glint-derived) carries dataset-provenance caveats - review before commercial redistribution.
- CompreFace: Apache-2.0 software; its default embedding models (FaceNet/ MobileFaceNet/ArcFace variants) have their own training-data terms; verify. Age/gender plugins disabled.
- InsightFace code is MIT but its pretrained models (buffalo_l etc.) are non-commercial research only - NOT used by default; only an option if licensed.
- DeepFace and facenet-pytorch are reference alternatives (wrapper licenses MIT; model weights vary). Not bundled.
- Next.js/FastAPI/etc. permissive. Record in `docs/known-limitations.md`.

## 9. Scale and upgrade notes
On 4 vCPU/8 GB without GPU the supported envelope is ~4-6 cameras at 2 fps sampling with CompreFace on CPU. Needs GPU or more hardware when: > 6 cameras; > 5 fps sampling; high-res main streams; galleries > ~50k embeddings (move SFace search to pgvector/FAISS); concurrent recognition > ~10/s. Marked in deployment guide.

## 10. Incident handling
Breach: rotate `JWT_SECRET`/`SERVICE_TOKEN` (invalidates sessions), rotate MinIO/DB creds, review `audit_logs`, notify DPO per legal timelines. Misidentification complaint: use audit + raw event to investigate; delete/correct sighting via review reject.
