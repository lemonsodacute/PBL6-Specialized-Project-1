# YOLO26n Train 4

Follow-up diagnosis on 10 December 2026: visual inspection showed that the original montage phone expectation came from Train 3 false positives on smartwatches. A separate real photograph does expose a reproducible Train 4 phone miss. See [phone diagnosis and current test results](yolo-phone-diagnosis.md). The initial results below are retained as historical evidence.

The object detector uses `backend/models/proctoring/multitier/yolo26_results_lan4/yolo26n_lan4_6cls/weights/best.pt`. The original Train 3 directory remains available for rollback. `backend/proctor_worker/yolo_model.py` owns the active checkpoint, ordered class names and validation image. Both the inference child and the Pydantic protocol import this contract. Startup rejects a checkpoint whose numeric class mapping differs.

| ID | Class |
| --- | --- |
| 0 | person |
| 1 | book |
| 2 | cell phone |
| 3 | laptop |
| 4 | headphone |
| 5 | smartwatch |

The archive's `summary/model_summary.csv` reports **mAP50 = 95.07%** and **mAP50-95 = 70.00%**. These are supplied evaluation metrics. Local integration checks measure loading, inference, validation and alert delivery. The archive includes annotated validation montages, so these checks do not constitute a new accuracy evaluation on raw held-out frames.

Train 4 SHA-256 is `650e4e25b77b0825c3efc6f13629c8ceca4a72318e0692d8b92b561ae9d4b323`. Train 3 SHA-256 is `a9c21c724c63ec38b97d4f36725c46d08a58cb88bbc653ce05077c20cbc3edc3`.

Inference retains confidence 0.25, IoU 0.45, image size 640 and CPU execution. Event confidence tiers, severity, timing and the laptop policy remain defined by the existing application policy. Laptop has no automatic prohibited-object event. Removing the tv class shifts headphone to ID 4 and smartwatch to ID 5. Persisted application events use semantic labels and event types.

## Run the integration checks

From the repository root in PowerShell, using the existing environments and the isolated QA runtime configuration created by `tests/qa/runtime.py prepare`.

```powershell
backend/.venv/Scripts/python.exe tests/qa/yolo_lan4.py
```

The test starts one private worker on loopback port 8765, checks READY, submits three validation montages, validates returned IDs and labels, then runs the real frame pipeline against an isolated SQLite fixture. It checks database events, the teacher WebSocket and student warning responses. Related object-policy, proctor pipeline, evidence, locking, gaze and geometry regressions run afterward. Results are written under `artifacts/yolo-lan4`. Stop any existing worker on port 8765 before running this command.

The real pipeline retains the original Train 3 montage with its corrected smartwatch expectation and a Train 4 headphone case using the first tile of the supplied validation montage. Cropping preserves the earbud at the worker input resolution. The follow-up diagnosis adds two raw phone photographs, enabled by PROCTOR_PHONE_SAMPLES as documented in the diagnosis report. No labels or predictions are injected into inference. This confirms application delivery using recorded images and the real worker. Browser rendering and physical webcam behavior are outside these checks.

## Rollback

Stop the worker and backend so both processes reload the same contract. In `backend/proctor_worker/yolo_model.py`, restore the checkpoint suffix to `yolo26_results/yolo26n_7cls/weights/best.pt`, set LABELS to `('person', 'book', 'cell phone', 'laptop', 'tv', 'headphone', 'smartwatch')`, and restore the validation image suffix to `yolo26_results/yolo26n_eval_conf025/val_batch0_labels.jpg`. Restart both processes and verify worker health. The protocol range follows LABELS automatically. The Train 4-specific contract tests intentionally require six classes and should be interpreted against the selected release.

Gaze, neutral baseline calibration, face verification and OCR source are outside this model migration. Existing environment interpreters are reused.

## Initial integration results on 10 December 2026

The existing YOLO interpreter uses Ultralytics 8.4.198, torch 2.15.0 and NumPy 2.5.4. The new checkpoint loaded successfully and the authenticated worker health response reported YOLO READY with model_loaded true. Startup validates all six numeric IDs against the checkpoint's own names dictionary.

| Suite | Passed | Failed | Skipped |
| --- | --- | --- | --- |
| Object contract, policy, pipeline, evidence, locking, worker isolation and gaze regressions | 114 | 0 | 0 |
| MediaPipe geometry in the existing proctor interpreter | 9 | 0 | 0 |
| Real worker to application database, teacher WebSocket and student warnings | 1 | 1 | 0 |
| Total | 124 | 1 | 0 |

Three full Train 4 montages were also submitted to the HTTP worker. At 640 px, batch 0 returned laptop detections and batches 1–2 returned no detections above the existing threshold. This input packs many small photographs into one frame. A separate first-tile earbud crop produced a headphone detection and the real pipeline test verified object_headphone and face_not_detected persisted in SQLite and delivered to the teacher WebSocket and student warnings endpoint. The persisted events have is_simulated false.

The initial phone expectation failed on the original Train 3 montage with the new checkpoint. The observed events were face_not_detected and object_prohibited from smartwatch detections. The expected object_phone event was absent; original evidence remains in `artifacts/yolo-lan4/integration.log` and `previous-sample.log`. Subsequent visual review established that the Train 3 phone boxes enclosed smartwatches, so the original interpretation as a phone regression was incorrect. The fixture now checks smartwatch delivery. A new raw photograph of a phone over a laptop exposes a genuine missed detection and remains a failing test with a nonzero runner exit code. See the follow-up report for reproduction commands and current totals. Confidence thresholds and temporal policy remain unchanged.

The initial attempt using the entire Train 4 montage for the phone expectation also failed. Its log is retained as `artifacts/yolo-lan4/montage-integration-initial.log`.

Evidence files include `health.json`, `inference.json`, `integration.log`, `regression.log`, `geometry.log` and `status.json` under `artifacts/yolo-lan4`. SHA-256 verification confirms the Train 3 checkpoint retained its original bytes. No training or environment installation was performed.

Changed files for this migration are the root README, worker README, worker protocol, YOLO inference child, probe script, real worker HTTP tests and the historical evaluation document. Added files are the shared yolo_model.py contract, test_yolo_lan4.py, tests/qa/yolo_lan4.py, this technical note and the extracted Train 4 model package. Pre-existing local changes were retained.
