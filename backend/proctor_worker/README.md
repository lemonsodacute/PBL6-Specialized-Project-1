# Local proctor inference worker

**26 November 2026:** AI alerts now count immediately toward the exam's configured lock threshold alongside browser violations. Accepted camera alerts save private representative photographs. Teachers can dismiss false alerts and explicitly reopen an attempt below the threshold. See [evidence, counting and reopening](../../docs/proctor-evidence-lock-20261126.md). This supersedes historical notes about metadata-only intake and no automatic attempt lock.

The backend sends sampled JPEG or PNG bytes to one authenticated worker on 127.0.0.1:8765. The service returns measurements. The 12 November 2026 audit, fixes, test results and physical-webcam checklist are in [the gaze audit report](../../docs/proctoring-gaze-audit-20261112.md). Only the main backend binds them to a student, exam and active attempt, applies review policy and persists events.

## Run on this Windows machine

From the backend directory, start the worker before starting the normal backend. The local development configuration enables the built-in profiles. Restart an already-running backend to load them.

```powershell
.\.venv-proctor\Scripts\python.exe -B -m proctor_worker --init-key
.\.venv-proctor\Scripts\python.exe -B -m proctor_worker
```

The key in `private/proctor-worker.key` is generated once and read by both services. Keep it on the backend host. The worker has no browser CORS configuration, rejects Origin-bearing requests and requires the key for both endpoints. Use one worker process and one backend process for local testing. The existing temporal state is process-local. Multi-worker deployment requires attempt affinity or shared temporal state and separate capacity testing.

## Recreate the two isolated interpreters

MediaPipe 1.2.0 declares opencv-contrib-python. Ultralytics 8.4.198 declares opencv-python. Both distributions own the cv2 binary. The worker therefore runs the unmodified YOLO package in one persistent child process. It communicates only through its parent's private standard streams. Each interpreter has one OpenCV distribution. Start these commands in `backend` using the existing Windows Python 3.12 installation.

```powershell
py -3.12 -m venv .venv-proctor
.\.venv-proctor\Scripts\python.exe -m pip install -r proctor_worker/requirements.txt
.\.venv-proctor\Scripts\python.exe -m pip check
py -3.12 -m venv proctor_worker/yolo_runtime/.venv
.\proctor_worker\yolo_runtime\.venv\Scripts\python.exe -m pip install -r proctor_worker/yolo_runtime/requirements.txt
.\proctor_worker\yolo_runtime\.venv\Scripts\python.exe -m pip check
```

The worker uses the Train 4 checkpoint `models/proctoring/multitier/yolo26_results_lan4/yolo26n_lan4_6cls/weights/best.pt`. YOLO loads and warms once at startup. The second model, `models/proctoring/multitier/face_landmarker.task`, is the official float16 version 1 file. Verify SHA-256 `64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff` when provisioning it. Startup uses local assets and runs inference on CPU. [Face Landmarker asset](https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task)

## API and scheduling

Send `X-Proctor-Worker-Key` on `GET /health` and `POST /infer?module=object_detection|gaze|both`. Send raw image bytes with the matching JPEG or PNG content type. The worker caps inputs at 1 MiB and two million pixels and rejects concurrent YOLO inference with HTTP 429; gaze has a separate single-flight task and a 1.5-second response deadline. An OK object response includes class ID, name, confidence and normalized xyxy boxes. An OK gaze response distinguishes a missing face from a missing runtime. Timings are elapsed milliseconds. The worker never stores frames.

The browser reuses the exam video. Its sampler is single-flight. The backend requests YOLO at most every 250 ms and gaze at most every 200 ms. Request, inference and persistence latency can reduce achieved rates. The API caps each local gaze inference wait at 400ms (or a smaller configured model timeout), so a stalled gaze request does not consume the general 5s model timeout before the browser can submit another frame. Slow gaze reports unavailable and restores its persisted baseline on recovery; the YOLO timeout is unchanged. The backend returns an acknowledgement to the student. A failure updates the existing module-health channel, resets broken continuity and generates no positive prediction. Restart the worker after a child exit or initialization failure.

The main backend defaults to monitoring off. Set `PROCTOR_MODEL_ENABLED=true` in an appropriate deployment and leave `PROCTOR_MODELS` unset to use the local profiles. Existing explicit custom profiles retain precedence. Neither camera capture nor the inference key belongs in a frontend environment variable.

### Student camera and neutral pose

Camera-required exams need a working local gaze provider. The API requires a fresh calibration tied to the student's single-use entry proof on start and resume, even if a client omits or disables the preparation flag. Exams without a camera keep their existing behavior. The page posts fresh JPEG frames to `/api/v1/proctoring/entry/{proof_id}/gaze/frame` and waits for `READY` before starting the attempt. Look straight ahead with both eyes open. The worker needs at least 15 stable samples spanning at least three seconds. If the proof expires, retry final verification. The server keeps only temporary measurements during this step and starts no exam clock or alert history.

The API freezes the baseline when the attempt starts. Reopening the same attempt preserves the first stored baseline. A reload requires fresh verification and neutral samples before continuing. The original deadline keeps running. Missing calibration returns HTTP 409 (GAZE_NOT_READY), and an unavailable provider blocks entry. Restart both the API and the local worker together after updating the protocol. Run one backend process locally. For multiple processes, route calibration and attempt creation to the same process or move the short-lived state to a shared store.

The floating camera requests `preview=true` on regular frame uploads. The face rectangle uses the MediaPipe face mesh in source coordinates, independently of the six YOLO labels. Green means centered, amber indicates a deviation, and red indicates unreliable or incomplete tracking. A missing face clears the rectangle and prompts the student, including when the camera is collapsed. The preview expires after one second and is never written into the baseline. An ordinary blink contributes no sample. A short blink with a valid neutral reference pose can span the existing 600 ms collection gap, but always interrupts direction timing. Warnings and locks use the existing event policy. Head direction is relative to the student's neutral pose and eye direction is relative to the eyes' neutral position. A student can turn their head while their eyes remain centered. The overlay is drawn separately from the video so it cannot appear in the next inference input.

For local debugging, **Xem khung YOLO gốc** also shows detections excluded from the regular preview. The backend provides this option in development, dev and local environments. A missing raw label indicates that the worker returned no detection for that class in that frame.

### Temporary live-frame diagnostics

Set `PROCTOR_DIAGNOSTICS=true` in the backend environment and restart the backend. Also set `$env:PROCTOR_DIAGNOSTICS='true'` before starting the worker in PowerShell, then reload the Student exam page. The worker reads its process environment, not `backend/.env`. Disable the flag in both processes after verification.

Backend/worker `proctor_pipeline` logs contain ephemeral frame correlation IDs, stage names, module statuses, counts, frame dimensions/byte counts and timings. The Student console uses `[proctor-input]`; detailed frame logs are enabled by the authenticated capabilities response. Warnings for capability failures, disabled models and unavailable frames are deduplicated even when diagnostics are off. Logs exclude images, tokens, worker keys, student/attempt identifiers and pose measurements. Existing, separately controlled gaze calibration logging is unchanged.

Follow `capabilities → frame_send → frame_received → worker_request → worker_infer → worker_response → worker_observation → temporal_policy → event_persistence → frame_committed → websocket_delivery → frame_ack`. A `temporal_reset` with `observation_gap` explains why slow inference/network traffic broke continuity. CPU load can delay either alert; the continuity limits remain in force. `websocket_delivery` reports target and successful-send counts, not recipient identifiers. PostgreSQL notifications reach this stage through the existing committed LISTEN/NOTIFY channel.

The November live-input fix replaces undefined settings references in both capabilities and frame acknowledgement. It also retries `CAMERA_SESSION_REQUIRED` during session startup; inactive/forbidden attempts still stop sampling. No detector thresholds or model assets changed. See `docs/proctoring-live-alerts-fix.md` at the repository root for verification scope and the physical-webcam retest.

## Review policy

The isolated YOLO/MediaPipe Worker reports **raw class/confidence and gaze measurements**, **not HIGH/MEDIUM/LOW**.
The trusted Backend assigns severity through `app/proctoring/local_policy.py` and verifies it again when storing each event. The Worker demo's red "NGUY HIỂM CAO" is a standalone HUD decision, not a field in the worker HTTP protocol.

| Actual Worker observation | Backend event | Review severity (provisional demonstration policy) |
| --- | --- | --- |
| `cell phone` | `object_phone` | MEDIUM from 50%, HIGH from 75%, same region observed ≥750 ms |
| `book` | `object_book` | MEDIUM from 50%, HIGH from 75%, same region observed ≥750 ms |
| `smartwatch` | `object_prohibited` | MEDIUM at 25–69%; HIGH from 70%, observed ≥450 ms |
| `headphone` | `object_headphone` | MEDIUM from 50%, HIGH from 75%, same region observed ≥750 ms; **eyeglass hinges can be mistaken for headphones** |
| two or more detected `person` boxes | `person_in_background` | MEDIUM when second confidence is 25–69%; HIGH from 70%, observed ≥600 ms |
| `KHONG_THAY_MAT` | `face_not_detected` | LOW after ≥2 seconds continuous absence |
| `LIEC_SANG_TRAI`, `LIEC_SANG_PHAI`, `LIEC_LEN_TREN`, `LIEC_XUONG_DUOI` | `gaze_away` | HIGH after ≥2 seconds continuous off-screen gaze |
| `QUAY_SANG_TRAI`, `QUAY_SANG_PHAI`, `CUI_XUONG_BAN`, `NGUA_LEN_TREN`, `NGHIENG_DAU` | `head_turned` | HIGH after ≥2 seconds continuous head deviation |
| `BINH_THUONG` | No event | No alert |
| `laptop` | Not configured | No automatic prohibition without an exam-specific rule |

A phone, book or headphone held or worn by the student, seen from 50% confidence for at least 750 ms, warns the student and counts toward the lock threshold at once. Detections in the background, with competing labels, without a visible person, or over the eyes (headphones) go to the invigilator and count only once confirmed. Dismissing a warning removes it from the count. Students can report a warning during the exam or from their alert history. In the event detail, invigilators can select the actual object and dismiss the warning.

For offline evaluation, run `python -m scripts.export_proctor_feedback` from `backend`. Its JSONL output pairs each current reviewer correction with the predicted class and available evidence IDs. Evidence keeps its existing expiry. Inspect the proposed boxes before using a sample for training.

The max observation gap is 900ms for objects and 600ms for gaze; the default event cooldown is 15 seconds, followed by the database's existing deduplication. A later stronger observation can raise an already aggregated MEDIUM event to HIGH, updating its teacher-visible priority; it never lowers an earlier priority.

**Safety and validity:** These confidence tiers are explicit *demonstration/review* settings, NOT empirically optimized thresholds. Gaze yaw/pitch/iris thresholds follow the research prototype but have not passed validation on a labeled set of real student webcam sequences. Brief glances, face occlusion, glasses, lighting, multiple people in posters or screens, and headphones can cause false positives; each alert is evidence for teacher review, not a cheating conclusion. Events do not automatically reduce grades or invalidate identity. They temporarily lock an attempt when its configured warning threshold is reached; teachers can review and reopen it. Calibrate class-specific thresholds with held-out data before using HIGH for disciplinary decisions.

To enable both local profiles, run the isolated Worker and Backend with `PROCTOR_MODEL_ENABLED=true`. Leave `PROCTOR_MODELS` unset so the default profiles are used; any explicit JSON override must be revised separately. Restart the Backend after changing the default policy; historical `DetectionEvent.severity` values are not rewritten automatically.

## Pose and calibration

The worker now runs `cv2.solvePnP` on 12 MediaPipe canonical 3D face points matched to image landmarks, followed by iterative refinement and a reprojection-error gate. Both template and camera use x-right/y-down/z-forward. Yaw is positive toward the student's right, pitch positive up, and roll positive clockwise in the image (student's left tilt). Intrinsics are approximated from frame dimensions; device-specific camera calibration remains unverified. The earlier rigid MediaPipe matrix is retained as a rigid-transform quality check and neutral-collection pose gate, preserving the existing bounds while the PnP baseline absorbs individual template offsets. See [OpenCV PnP](https://docs.opencv.org/4.13.0/d5/d1f/calib3d_solvePnP.html).

For each eye, the iris center is projected onto the eye-corner axis and the perpendicular eyelid axis. Horizontal coordinates are normalized by corner width, vertical by upper/lower lid aperture; positive means student's right/up. Translation, uniform resizing and in-plane rotation cancel. `eye_h`/`eye_v` are now the means of normalized left/right iris coordinates, tagged `measurement_source=iris_pnp`. Blendshapes guard blinks/inconsistent tracking only. The legacy `gaze_ratio` is diagnostic, never an alert input.

Each active attempt collects a median baseline for at least **3 seconds and 15 valid frames**, rejecting open-eye/geometry failures, obvious away poses and unstable samples. The baseline includes yaw/pitch/roll and all four eye-local iris coordinates. Run `python -m alembic upgrade head` before using this version. Migration `0027_gaze_baseline` stores the first baseline in a separate server-only table; subsequent writes cannot overwrite it. Reload, capture stop, idle cleanup, adapter timeout and API restart restore the same attempt's baseline. Old blendshape baselines cannot be reinterpreted as iris coordinates; incompatible sources show a diagnostic status instead of silently recalibrating.

The Student sees collecting, success, retry guidance or temporary unavailability even with DEV diagnostics disabled. Every eye/head direction owns its hysteresis (entry >1, exit <0.8) and 2-second temporal episode, so eye-only motion and simultaneous head/eye motion are recognized independently. The existing `gaze_away`/`head_turned` events preserve specific Student/Teacher labels, including left/right head tilt. Center/invalid observations end active temporal episodes; recorded review history stays available. No stale eye coordinates are reused through blinks, face loss or gaps. Numerical defaults remain yaw20?, pitch15?, roll25?, irisX0.35, irisY0.30; the iris units differ from earlier blendshapes and require real-world validation.

Implementation, formulas, before/after results, limitations and commands: [Neutral Baseline report (18?25 November 2026)](../../docs/proctoring-neutral-baseline-20261125.md).

### Regression check: phone detection vs. gaze

Phone/book/smartwatch/headphone object recognition still runs through the **independent** `local_yolo` adapter and YOLO child, with no changes to model weights, confidence tiers, temporal thresholds or incident deduplication. Gaze sample interval is now **200ms** (was 100ms) to reduce inference traffic on the shared CPU Worker; YOLO remains **250ms**. This is a load mitigation, not proof of why a particular webcam did not detect a phone.

If looking away alerts still arrive but a clearly visible phone never alerts:
1. Check that the isolated Worker is running with its YOLO child ready. From `backend/`, **do not print the key**:

```powershell
$key = (Get-Content .\private\proctor-worker.key -Raw).Trim()
try { Invoke-RestMethod -Uri 'http://127.0.0.1:8765/health' -Headers @{ 'X-Proctor-Worker-Key' = $key } }
finally { Remove-Variable key -ErrorAction SilentlyContinue }
```

Expected: `yolo: READY`, `model_loaded: true`. If `yolo: UNAVAILABLE`, investigate `proctor_worker/yolo_runtime/.venv`, startup logs, and model asset provisioning before changing gaze or object thresholds. Gaze being available **does not** imply YOLO is ready.
2. With `PROCTOR_DIAGNOSTICS=true` in **both** Backend and Worker processes, check `worker_infer` logs for `objects_status` and `phone_count`, and `temporal_policy` for `local_yolo` events. Remove the diagnostic flag after debugging.
3. In an active camera-required attempt, hold a phone clearly within the camera field for several seconds, and confirm **both** “Phát hiện điện thoại” and the exact gaze direction can be shown if both behaviors occur. A low-confidence or missed YOLO detection cannot be fixed by UI labels.
4. Use the dedicated regression tests. They use mocked detector measurements, **not** a real camera, so physical verification remains mandatory.

**Important for a live test:** set `PROCTOR_MODEL_ENABLED=true` in `backend/.env`, keep `PROCTOR_MODELS` unset (not `{}`), start the proctor worker and restart the FastAPI backend. Enter a new camera-required Student exam; **look directly at the camera for the initial calibration period**, then sustain one direction for 3–5 seconds before checking the Student popup and Teacher feed. Sampled-frame cadence on a busy CPU can stretch the time needed to collect 15 observations. If the model is disabled, the worker is unavailable, or the Student exam is not actively sending camera frames, no gaze alerts are possible. No model weights, object detection thresholds or phone/book/headphone event handling changed.

Baseline values are frozen in PostgreSQL per attempt and are never returned in production Student status responses. Temporal timers remain process-local: multi-process deployment still requires attempt affinity. Accuracy remains **uncalibrated against a representative webcam dataset**. A gaze alert is for teacher review, not proof of cheating.

### Live Student-camera calibration preparation

The image CLI is useful for asset diagnostics, but it does not measure the Student webcam. For a live DEV calibration, the existing authenticated Student camera sampler can send frames to `local_gaze`; calibration logs contain numerical measurements only; accepted camera alerts separately store private evidence photographs. With the opt-in flag enabled, the active Student attempt also shows a DEV calibration panel. It displays live worker measurements, relative direction and frozen baseline, lets the operator collect five-second pose samples, reports descriptive statistics, and exports numerical samples as JSON. The panel holds data in page memory only; clear or close the page to discard it. The data contains no frames or face images. Set this before starting/restarting the main backend:

```powershell
$env:PROCTOR_GAZE_CALIBRATION='true'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Keep `ENVIRONMENT=development` and `PROCTOR_MODEL_ENABLED=true` in `backend/.env`, use an exam with its existing camera session enabled, and open the active Student attempt. Select one of the eleven poses and click `Record 5s`; repeat each pose at least three times, returning to `LOOK_FORWARD` between poses. Keep the face centered, hold a steady distance and lighting, and move eyes without turning the head for the eye poses. The initial second is settling time. Frames without a face and samples with invalid values or large angle jumps are discarded. Review accepted and discarded counts before exporting. The panel and backend logs contain numerical readings only. Disable afterward with `$env:PROCTOR_GAZE_CALIBRATION='false'` and restart the backend. This DEV flag only enables numeric sampling/diagnostics; live direction alerts are instead controlled by `PROCTOR_MODEL_ENABLED`, the local gaze profile and the active camera input. Neither flag establishes real-world threshold calibration. Do not use prerecorded frames as evidence of browser-camera calibration.

## Historical verification on 2 November 2026 (before iris/PnP changes)

- Worker, private YOLO interpreter and main backend passed pip check. The full main-backend distribution/version fingerprint matched before and after installation.
- Grace Hopper portrait, full source resolution: yaw -0.17, pitch -6.06, roll -3.10 degrees, gaze ratio 0.510, BINH_THUONG. Six known rotations passed convention checks. This is a sanity check. Directional accuracy is uncalibrated.
- Fifteen warm 640×640 JPEG calls on the supplied validation montage averaged 197.3 ms for the YOLO child round trip, median 180.9 ms, nearest-rank p95 408.3 ms. One student workload only.
- The opt-in Chrome test exercised the production useExamMedia and useProctorInput hooks on an already active QA attempt using a prerecorded validation image as the camera. The signed-in teacher saw a real object_phone event on the actual dashboard after two observations. PostgreSQL persistence, WebSocket delivery, notification, bounding boxes, authorization, review, submission and the report screen passed. No physical webcam or identity-entry replay was used.
- One real missing-face frame followed by a portrait produced no alert. Sustained absence produced face_not_detected. A disconnected bridge returned UNAVAILABLE for both modules with zero events.
- The backend suites cover thresholds, cooldown, simulator guards, reporting and unchanged Face Verification. The production frontend built all 42 static pages. This worker is integrated but uncalibrated.

## Repeating the browser check

Use the existing isolated release QA database and frontend (localhost:3100) with the QA API on localhost:8001, `PROCTOR_MODEL_ENABLED=true`, and the worker running. Generate a fresh attempt with the existing guarded `scripts/proctoring_e2e_fixture.py` through `scripts/release_qa_runtime.py run`. The test requires a new attempt and submits it. All recording inputs are existing public QA assets.

Set `PROCTOR_WORKER_QA_BUNDLE` to a temporary JS bundle of `tests/fixtures/proctor-worker-camera.tsx`. Bundle with esbuild using the root tsconfig, defining `process.env.NEXT_PUBLIC_API_URL` as the JSON string `"http://localhost:8001"` and `process.env.NODE_ENV` as `"production"`. Set `PROCTOR_WORKER_QA_CAMERA` to a 640×640 YUV4MPEG2 (I420) replay of `val_batch0_labels.jpg`. Set `PROCTOR_WORKER_QA=1`, `PLAYWRIGHT_BASE_URL=http://localhost:3100`, `PLAYWRIGHT_CHANNEL=chrome`, then run `npx playwright test tests/e2e/proctor-worker-real.spec.ts --workers=1` from the repository root. The capture page tests the post-entry camera hooks without modifying student identity records.

## Repeated short-glance review (25 November 2026)

The backend now tracks completed short glances in a 30-second window. A 0.5-second neutral grace groups nearby glances for counting only; it never joins neutral time into the continuous 2-second HIGH timer. Completed short glances produce a separate MEDIUM `gaze_repeated` event at 5 seconds total, 10 glances, or at least 3 glances containing one direction with 4 seconds total and 70% directional share. For endless returns shorter than grace, the measured duration of the open cluster can also reach the 5-second total rule; it does not count as multiple completed glances. Continuous HIGH episodes are excluded from this short-glance review. Invalid frames/gaps break unfinished glances, simultaneous head/eye signals do not double-count time, and another MEDIUM event needs both 10 seconds of cooldown and new evidence. These heuristics require physical-webcam validation.

Statistics and messages use the existing DB/WebSocket/Student/Teacher path. Since 26 November, accepted camera alerts also store private evidence photographs; no separate CSV logs are added. Rolling statistics are adapter-local and reset on restart/reload, while the persisted baseline and recorded alert history remain intact. Explicit custom profiles must include the new `gaze_repeated` policy and `LIEC_LAP_LAI` mapping to enable this signal; the built-in local profile includes them.

For offline review of numeric DEV calibration exports, run `.venv/Scripts/python.exe -m scripts.gaze_threshold_report export.json` from backend. Only valid `iris_pnp` samples are accepted; no values are applied automatically. Do not tune iris scales from the standalone script's blendshape CSV. See [the comparison, design decisions and tests](../../docs/gaze-friend-review-20261125.md).

## Train 4 contract

The six ordered classes are person, book, cell phone, laptop, headphone and smartwatch. The shared contract is in proctor_worker/yolo_model.py. Supplied mAP50 is 95.07% and mAP50-95 is 70.00%. See [migration and rollback](../../docs/yolo-train4-integration.md).
