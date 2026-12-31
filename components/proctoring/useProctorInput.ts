'use client';
import { apiOrigin } from '@/lib/api-origin';
import { useEffect, type RefObject } from 'react';
import type { FacePreview } from './FaceFrame';
import { createFaceAbsenceReminder } from './faceAbsence';
import { createEyeReminder, createHeadTurnReminder } from './headTurn';
import { isLocalReminder, type LocalReminder } from './StudentWarnings';
import type { PreviewSink } from './CameraOverlay';
import { getSessionToken, fetchWithSession } from '@/lib/api';
import { ClientScreening, supportedProfile, type ClientProfile } from './clientScreening';

export type ScreeningMode = 'local' | 'server' | 'legacy' | 'loading' | 'calibrating' | 'unavailable' | null;

export type GazeCalibrationSample = {
  timestamp: string; yaw: number | null; pitch: number | null; roll: number | null;
  gaze_ratio: number | null; face_detected: boolean; raw_direction: string | null;
  eye_h?: number | null; eye_v?: number | null; blink?: boolean | null; tracking_valid?: boolean;
  iris_left_x?: number | null; iris_left_y?: number | null; iris_right_x?: number | null; iris_right_y?: number | null;
  calibration_status?: string; direction?: string | null; gaze_state?: string; head_state?: string;
  baseline?: Record<string, number> | null;
};
export type GazeCalibrationProgress = { face?: FacePreview; status: 'COLLECTING' | 'READY' | 'NEEDS_NEUTRAL' | 'UNAVAILABLE' | 'INCOMPATIBLE'; valid_frames: number; required_frames: number };
export function calibrationProgress(value: unknown): GazeCalibrationProgress | null {
  if (!value || typeof value !== 'object') return null;
  const item = value as GazeCalibrationProgress;
  return ['COLLECTING', 'READY', 'NEEDS_NEUTRAL', 'UNAVAILABLE', 'INCOMPATIBLE'].includes(item.status)
    && Number.isInteger(item.valid_frames) && item.valid_frames >= 0
    && Number.isInteger(item.required_frames) && item.required_frames > 0 ? item : null;
}

/** No frame enters React state; no model/cadence means no camera sampling at all. */
export function useProctorInput(attemptId: string | undefined, enabled: boolean, video: RefObject<HTMLVideoElement | null>, onCalibrationEnabled?: (enabled: boolean) => void, onCalibrationSample?: (sample: GazeCalibrationSample) => void, onCalibrationProgress?: (progress: GazeCalibrationProgress | null) => void, onLocked?: () => void, preview?: PreviewSink, onMode?: (mode: ScreeningMode) => void, onWarning?: () => void, onLocalWarning?: (type: LocalReminder) => void) {
  useEffect(() => {
    onMode?.(null);
    onCalibrationProgress?.(null);
    preview?.current?.(null, 1);
    if (!attemptId || !enabled) return;
    let screening: ClientScreening | undefined;
    let profileKey = '', calibrated = false;
    let lastProgress = '';
    let localCooldown = 0, retryUploadAt = 0;
    let checkAbsence = createFaceAbsenceReminder();
    let checkEyes = createEyeReminder();
    let checkTurn = createHeadTurnReminder();
    let lastVideoTime = -1;
    // Frames the server asked for at random, whatever local screening says.
    let spotFrames = 0;
    const publishProgress = (progress: GazeCalibrationProgress | null) => {
      calibrated = progress?.status === 'READY';
      const key = JSON.stringify(progress);
      if (key !== lastProgress) { lastProgress = key; onCalibrationProgress?.(progress); }
    };
    let disposed = false, busy = false, interval = 0, failures = 0, checkedAt = 0, capabilityRequestFailed = false;
    let diagnostics = false, lastWarning = '', gazeEnabled = false;
    const unavailable = () => { if (!disposed && gazeEnabled) publishProgress({ status: 'UNAVAILABLE', valid_frames: 0, required_frames: 15 }); };
    let timer: ReturnType<typeof setTimeout>, controller: AbortController | null = null;
    const canvas = document.createElement('canvas');
    const path = `/proctoring/sessions/${encodeURIComponent(attemptId)}`;
    const root = apiOrigin().replace(/\/$/, '') + '/api/v1';
    const schedule = (delay: number) => { if (!disposed) timer = setTimeout(tick, delay); };
    // Only fixed categories/statuses: never URLs, attempt IDs, tokens or frame content.
    const warn = (reason: string, status?: number) => {
      if (disposed || lastWarning === reason) return;
      lastWarning = reason; console.warn('[proctor-input]', { reason, status });
    };
    const diagnose = (stage: string, detail: Record<string, unknown> = {}) => {
      if (diagnostics && !disposed) console.info('[proctor-input]', { stage, ...detail });
    };
    const stopScreening = () => {
      screening?.close(); screening = undefined;
      checkAbsence = createFaceAbsenceReminder();
      checkEyes = createEyeReminder();
      checkTurn = createHeadTurnReminder();
      lastVideoTime = -1;
    };
    const fallback = () => {
      stopScreening();
      warn('client_screening_unavailable');
      onMode?.('server');
    };
    const capabilities = async () => {
      checkedAt = Date.now();
      controller = new AbortController();
      const timeout = setTimeout(() => controller?.abort(), 15000);
      try {
        const token = getSessionToken();
        const response = await fetchWithSession(root + path + '/input-capabilities', { credentials: 'include',
          signal: controller.signal, headers: token ? { Authorization: `Bearer ${token}` } : {} });
        if (disposed) return;
        if (!response.ok) throw new Error(`Input capabilities unavailable (${response.status})`);
        const payload = await response.json() as { data?: { enabled?: boolean; frame_interval_ms?: number | null; gaze_calibration_enabled?: boolean; gaze_calibration?: unknown; diagnostics_enabled?: boolean; client_screening?: ClientProfile; spot_check_frames?: number } };
        if (disposed) return;
        const result = payload.data;
        if (!result) throw new Error('Input capabilities response was incomplete');
        interval = result.enabled && typeof result.frame_interval_ms === 'number' && result.frame_interval_ms >= 100 ? result.frame_interval_ms : 0;
        spotFrames = Number.isInteger(result.spot_check_frames) ? Math.max(0, result.spot_check_frames!) : 0;
        diagnostics = Boolean(result.diagnostics_enabled);
        diagnose('capabilities', { enabled: Boolean(interval), frame_interval_ms: interval });
        if (!interval) warn('models_disabled_or_unconfigured');
        capabilityRequestFailed = false;
        onCalibrationEnabled?.(Boolean(result.gaze_calibration_enabled));
        const progress = calibrationProgress(result.gaze_calibration);
        gazeEnabled = Boolean(progress);
        publishProgress(progress);
        const profile = interval && !result.gaze_calibration_enabled ? result.client_screening : undefined;
        const nextKey = JSON.stringify(profile ?? null);
        if (profileKey !== nextKey || !screening) {
          profileKey = nextKey;
          stopScreening();
          if (supportedProfile(profile)) {
            try {
              screening = new ClientScreening(profile);
              onMode?.('loading');
            } catch { fallback(); }
          } else onMode?.(interval ? 'legacy' : null);
        }
      } catch { if (disposed) return; stopScreening(); onMode?.('unavailable'); interval = 0; capabilityRequestFailed = true; warn('capabilities_unavailable'); unavailable(); if (!disposed) onCalibrationEnabled?.(false); }
      finally { clearTimeout(timeout); }
      schedule(interval || (capabilityRequestFailed ? 5000 : 60000));
    };
    let uploading = false;
    const retryDelay = () => failures ? Math.min(30000, 1000 * 2 ** failures) : 0;
    const upload = async (started: number, localPreview: boolean) => {
      uploading = true;
      try {
        const blob = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, 'image/jpeg', .75));
        if (disposed || !blob) return;
        const form = new FormData(); form.append('frame', blob, 'camera.jpg');
        if (preview?.current) form.append('preview', 'true');
        // The browser already counts what it sees. The server then only confirms.
        if (localPreview) form.append('screened', 'true');
        const token = getSessionToken(); controller = new AbortController();
        const trace = diagnostics ? crypto.randomUUID() : undefined;
        diagnose('frame_send', { trace, width: canvas.width, height: canvas.height, bytes: blob.size });
        const timeout = setTimeout(() => controller?.abort(), 15000);
        try {
          const response = await fetchWithSession(root + path + '/frame', { method: 'POST', body: form, credentials: 'include', signal: controller.signal,
            headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(trace ? { 'X-Proctor-Trace': trace } : {}) } });
          if (disposed) return;
          if ([403, 409].includes(response.status)) {
            const body = await response.json().catch(() => null);
            if (response.status === 409 && body?.error?.code === 'CAMERA_SESSION_REQUIRED') {
              // Session startup runs independently of capture. Keep sampling once it commits.
              warn('camera_session_pending', response.status);
              failures = Math.min(failures + 1, 5); return;
            }
            warn('attempt_inactive_or_forbidden', response.status); stopScreening(); disposed = true; return;
          }
          if (response.status === 503) { warn('models_unavailable', response.status); onMode?.('unavailable'); unavailable(); stopScreening(); interval = 0; failures = 1; return; }
          if (!response.ok) throw new Error('Monitoring input unavailable');
          const acknowledgement = await response.json();
          if (acknowledgement?.data?.attempt_status === 'terminated') { disposed = true; stopScreening(); onLocked?.(); return; }
          if (disposed) return;
          if (acknowledgement?.data?.warnings_changed === true) onWarning?.();
          const overlay = acknowledgement?.data?.preview;
          if (overlay && !localPreview && performance.now() - started < 2300) preview?.current?.(overlay, canvas.width / canvas.height);
          const progress = calibrationProgress(acknowledgement?.data?.gaze_calibration);
          if (progress) { gazeEnabled = true; publishProgress(progress); }
          diagnose('frame_ack', { trace, processed: acknowledgement?.data?.processed === true, elapsed_ms: Math.round(performance.now() - started) });
          if (acknowledgement?.data?.processed !== true) throw new Error('Monitoring input deferred');
          if (spotFrames) spotFrames--;
          const sample = acknowledgement?.data?.gaze_calibration_sample;
          if (sample && typeof sample.timestamp === 'string' && typeof sample.face_detected === 'boolean') onCalibrationSample?.(sample as GazeCalibrationSample);
          failures = 0; lastWarning = '';
        } finally { clearTimeout(timeout); }
      } catch {
        warn('frame_unavailable_or_deferred');
        unavailable();
        failures = Math.min(failures + 1, 5);
      } finally {
        uploading = false;
        // Back off frame uploads without interrupting local camera feedback.
        retryUploadAt = performance.now() + retryDelay();
      }
    };
    const tick = async () => {
      if (disposed || busy) return;
      if (!uploading && (!interval || Date.now() - checkedAt >= (screening ? 20000 : 60000))) { await capabilities(); return; }
      if (uploading && !screening?.loaded) { schedule(interval || 250); return; }
      const source = video.current;
      if (!source || source.readyState < 2 || !source.videoWidth || !source.videoHeight) { diagnose('video_not_ready'); schedule(interval); return; }
      busy = true;
      const started = performance.now();
      try {
        // Do not verify an old frame captured before the models finished loading.
        if (screening && (!screening.profile.gaze || calibrated)) {
          const ready = await screening.ready;
          if (disposed) return;
          if (!ready) fallback();
          if (source !== video.current || source.readyState < 2 || !source.videoWidth) return;
        }
        const width = Math.min(source.videoWidth, 640);
        const height = Math.max(1, Math.round(source.videoHeight * width / source.videoWidth));
        if (canvas.width !== width || canvas.height !== height) {
          canvas.width = width;
          canvas.height = height;
        }
        localCooldown = 0;
        const context = canvas.getContext('2d');
        if (!context) throw new Error('Capture unavailable');
        // Capture the unmirrored source; preview CSS transforms must not flip anatomy.
        context.drawImage(source, 0, 0, canvas.width, canvas.height);
        // Local advice must not wait for the server to collect its neutral frames.
        // Until calibration completes every available upload slot is still used.
        if (screening?.loaded) {
          try {
            const capturedAt = performance.now(), videoTime = source.currentTime;
            // The worker can return face data before object detection finishes.
            // Count that camera frame once, even if both messages contain the face.
            const observeFace = (face?: FacePreview, head?: string, eyes?: string) => {
              if (disposed || !screening?.profile.gaze || !face || videoTime === lastVideoTime) return;
              lastVideoTime = videoTime;
              if (checkAbsence(face.status, capturedAt)) onLocalWarning?.('face_not_detected');
              const turn = checkTurn(face.status, head, capturedAt);
              if (turn) onLocalWarning?.(turn);
              const eyeSignal = checkEyes(face.status, eyes, capturedAt, head);
              if (eyeSignal) onLocalWarning?.(eyeSignal);
            };
            const local = await screening.inspect(canvas, update => {
              observeFace(update.face, update.head, update.eyes);
              if (!disposed) preview?.current?.(update, canvas.width / canvas.height);
            });
            if (disposed || !screening) return;
            observeFace(local.preview.face, local.preview.head, local.preview.eyes);
            const collecting = screening.profile.gaze && !calibrated;
            if (local.preview.phoneReminder) onLocalWarning?.('object_phone');
            for (const kind of local.preview.objectReminders ?? []) if (isLocalReminder(kind)) onLocalWarning?.(kind);
            onMode?.(collecting ? 'calibrating' : 'local');
            if (!collecting && !local.verify && !spotFrames) {
              // Reserve time for typing and scrolling on slower devices. A
              // candidate bypasses this pause so verification keeps its cadence.
              localCooldown = Math.min(200, Math.round((performance.now() - started) / 2));
              failures = 0;
              preview?.current?.(local.preview, canvas.width / canvas.height);
              diagnose('screened_locally');
              return; // No JPEG encoding or upload for ordinary frames.
            }
            // Show the current camera reading while awaiting the server decision.
            preview?.current?.(local.preview, canvas.width / canvas.height);
            diagnose('verification_requested');
          } catch {
            if (disposed) return;
            fallback();
          }
        } else if (screening) onMode?.('calibrating');
        // One upload at a time. Keep giving the student feedback while the
        // previous frame is being verified, without buffering camera images.
        const localPreview = Boolean(screening?.loaded);
        if (uploading || (localPreview && performance.now() < retryUploadAt)) return;
        const task = upload(started, localPreview);
        if (!localPreview) await task;
      } catch {
        warn('frame_unavailable_or_deferred'); unavailable(); failures = Math.min(failures + 1, 5);
        localCooldown = retryDelay();
      } finally {
        busy = false;
        schedule(Math.max(localCooldown, interval - (performance.now() - started), screening?.loaded ? 0 : retryDelay()));
      }
    };
    void capabilities();
    return () => {
      disposed = true; stopScreening(); clearTimeout(timer); controller?.abort(); canvas.width = canvas.height = 0;
      const token = getSessionToken();
      if (token) void fetch(root + path + '/input', { method: 'DELETE', credentials: 'include', keepalive: true, headers: { Authorization: `Bearer ${token}` } }).catch(() => {});
    };
  }, [attemptId, enabled, video, onCalibrationEnabled, onCalibrationSample, onCalibrationProgress, onLocked, preview, onMode, onWarning, onLocalWarning]);
}
