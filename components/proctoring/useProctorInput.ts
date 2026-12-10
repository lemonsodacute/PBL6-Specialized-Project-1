'use client';
import { useEffect, type RefObject } from 'react';
import { getSessionToken } from '@/lib/api';

export type GazeCalibrationSample = {
  timestamp: string; yaw: number | null; pitch: number | null; roll: number | null;
  gaze_ratio: number | null; face_detected: boolean; raw_direction: string | null;
  eye_h?: number | null; eye_v?: number | null; blink?: boolean | null; tracking_valid?: boolean;
  iris_left_x?: number | null; iris_left_y?: number | null; iris_right_x?: number | null; iris_right_y?: number | null;
  calibration_status?: string; direction?: string | null; gaze_state?: string; head_state?: string;
  baseline?: Record<string, number> | null;
};
export type GazeCalibrationProgress = { status: 'COLLECTING' | 'READY' | 'NEEDS_NEUTRAL' | 'UNAVAILABLE' | 'INCOMPATIBLE'; valid_frames: number; required_frames: number };
function calibrationProgress(value: unknown): GazeCalibrationProgress | null {
  if (!value || typeof value !== 'object') return null;
  const item = value as GazeCalibrationProgress;
  return ['COLLECTING', 'READY', 'NEEDS_NEUTRAL', 'UNAVAILABLE', 'INCOMPATIBLE'].includes(item.status)
    && Number.isInteger(item.valid_frames) && item.valid_frames >= 0
    && Number.isInteger(item.required_frames) && item.required_frames > 0 ? item : null;
}

/** No frame enters React state; no model/cadence means no camera sampling at all. */
export function useProctorInput(attemptId: string | undefined, enabled: boolean, video: RefObject<HTMLVideoElement | null>, onCalibrationEnabled?: (enabled: boolean) => void, onCalibrationSample?: (sample: GazeCalibrationSample) => void, onCalibrationProgress?: (progress: GazeCalibrationProgress | null) => void, onLocked?: () => void) {
  useEffect(() => {
    onCalibrationProgress?.(null);
    if (!attemptId || !enabled) return;
    let lastProgress = '';
    const publishProgress = (progress: GazeCalibrationProgress | null) => {
      const key = JSON.stringify(progress);
      if (key !== lastProgress) { lastProgress = key; onCalibrationProgress?.(progress); }
    };
    let disposed = false, busy = false, interval = 0, failures = 0, checkedAt = 0, capabilityRequestFailed = false;
    let diagnostics = false, lastWarning = '', gazeEnabled = false;
    const unavailable = () => { if (!disposed && gazeEnabled) publishProgress({ status: 'UNAVAILABLE', valid_frames: 0, required_frames: 15 }); };
    let timer: ReturnType<typeof setTimeout>, controller: AbortController | null = null;
    const canvas = document.createElement('canvas');
    const path = `/proctoring/sessions/${encodeURIComponent(attemptId)}`;
    const root = (process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000').replace(/\/$/, '') + '/api/v1';
    const schedule = (delay: number) => { if (!disposed) timer = setTimeout(tick, delay); };
    // Only fixed categories/statuses: never URLs, attempt IDs, tokens or frame content.
    const warn = (reason: string, status?: number) => {
      if (disposed || lastWarning === reason) return;
      lastWarning = reason; console.warn('[proctor-input]', { reason, status });
    };
    const diagnose = (stage: string, detail: Record<string, unknown> = {}) => {
      if (diagnostics && !disposed) console.info('[proctor-input]', { stage, ...detail });
    };
    const capabilities = async () => {
      checkedAt = Date.now();
      controller = new AbortController();
      const timeout = setTimeout(() => controller?.abort(), 15000);
      try {
        const token = getSessionToken();
        const response = await fetch(root + path + '/input-capabilities', { credentials: 'include',
          signal: controller.signal, headers: token ? { Authorization: `Bearer ${token}` } : {} });
        if (disposed) return;
        if (!response.ok) throw new Error(`Input capabilities unavailable (${response.status})`);
        const payload = await response.json() as { data?: { enabled?: boolean; frame_interval_ms?: number | null; gaze_calibration_enabled?: boolean; gaze_calibration?: unknown; diagnostics_enabled?: boolean } };
        const result = payload.data;
        if (!result) throw new Error('Input capabilities response was incomplete');
        interval = result.enabled && typeof result.frame_interval_ms === 'number' && result.frame_interval_ms >= 100 ? result.frame_interval_ms : 0;
        diagnostics = Boolean(result.diagnostics_enabled);
        diagnose('capabilities', { enabled: Boolean(interval), frame_interval_ms: interval });
        if (!interval) warn('models_disabled_or_unconfigured');
        capabilityRequestFailed = false;
        onCalibrationEnabled?.(Boolean(result.gaze_calibration_enabled));
        const progress = calibrationProgress(result.gaze_calibration);
        gazeEnabled = Boolean(progress);
        publishProgress(progress);
      } catch { interval = 0; capabilityRequestFailed = true; warn('capabilities_unavailable'); unavailable(); if (!disposed) onCalibrationEnabled?.(false); }
      finally { clearTimeout(timeout); }
      schedule(interval || (capabilityRequestFailed ? 5000 : 60000));
    };
    const tick = async () => {
      if (disposed || busy) return;
      if (!interval || Date.now() - checkedAt >= 60000) { await capabilities(); return; }
      const source = video.current;
      if (!source || source.readyState < 2 || !source.videoWidth || !source.videoHeight) { diagnose('video_not_ready'); schedule(interval); return; }
      busy = true;
      const started = performance.now();
      try {
        canvas.width = Math.min(source.videoWidth, 640);
        canvas.height = Math.max(1, Math.round(source.videoHeight * canvas.width / source.videoWidth));
        const context = canvas.getContext('2d');
        if (!context) throw new Error('Capture unavailable');
        // Capture the unmirrored source; preview CSS transforms must not flip anatomy.
        context.drawImage(source, 0, 0, canvas.width, canvas.height);
        const blob = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, 'image/jpeg', .75));
        if (disposed || !blob) return;
        const form = new FormData(); form.append('frame', blob, 'camera.jpg');
        const token = getSessionToken(); controller = new AbortController();
        const trace = diagnostics ? crypto.randomUUID() : undefined;
        diagnose('frame_send', { trace, width: canvas.width, height: canvas.height, bytes: blob.size });
        const timeout = setTimeout(() => controller?.abort(), 15000);
        try {
          const response = await fetch(root + path + '/frame', { method: 'POST', body: form, credentials: 'include', signal: controller.signal,
            headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(trace ? { 'X-Proctor-Trace': trace } : {}) } });
          if (disposed) return;
          if ([403, 409].includes(response.status)) {
            const body = await response.json().catch(() => null);
            if (response.status === 409 && body?.error?.code === 'CAMERA_SESSION_REQUIRED') {
              // Session startup runs independently of capture. Keep sampling once it commits.
              warn('camera_session_pending', response.status);
              failures = Math.min(failures + 1, 5); return;
            }
            warn('attempt_inactive_or_forbidden', response.status); disposed = true; return;
          }
          if (response.status === 503) { warn('models_unavailable', response.status); unavailable(); interval = 0; failures = 0; return; }
          if (!response.ok) throw new Error('Monitoring input unavailable');
          const acknowledgement = await response.json();
          if (acknowledgement?.data?.attempt_status === 'terminated') { disposed = true; onLocked?.(); return; }
          const progress = calibrationProgress(acknowledgement?.data?.gaze_calibration);
          if (progress) { gazeEnabled = true; publishProgress(progress); }
          diagnose('frame_ack', { trace, processed: acknowledgement?.data?.processed === true, elapsed_ms: Math.round(performance.now() - started) });
          if (acknowledgement?.data?.processed !== true) throw new Error('Monitoring input deferred');
          const sample = acknowledgement?.data?.gaze_calibration_sample;
          if (sample && typeof sample.timestamp === 'string' && typeof sample.face_detected === 'boolean') onCalibrationSample?.(sample as GazeCalibrationSample);
          failures = 0; lastWarning = '';
        } finally { clearTimeout(timeout); }
      } catch { warn('frame_unavailable_or_deferred'); unavailable(); failures = Math.min(failures + 1, 5); }
      finally { busy = false; schedule(Math.max(0, interval - (performance.now() - started), failures ? Math.min(30000, 1000 * 2 ** failures) : 0)); }
    };
    void capabilities();
    return () => {
      disposed = true; clearTimeout(timer); controller?.abort(); canvas.width = canvas.height = 0;
      const token = getSessionToken();
      if (token) void fetch(root + path + '/input', { method: 'DELETE', credentials: 'include', keepalive: true, headers: { Authorization: `Bearer ${token}` } }).catch(() => {});
    };
  }, [attemptId, enabled, video, onCalibrationEnabled, onCalibrationSample, onCalibrationProgress, onLocked]);
}
