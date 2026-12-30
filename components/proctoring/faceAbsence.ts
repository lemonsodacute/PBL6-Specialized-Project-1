import type { FacePreview } from './FaceFrame';

// Match the server's missing-face window. Only fresh camera samples count:
// no timeout can turn a paused camera or a slow inference into an absence.
const missingMs = 2000;
const maxGapMs = 1200;

export function createFaceAbsenceReminder() {
  let first = 0, last = -Infinity, samples = 0, reminded = false;
  return (status: FacePreview['status'] | undefined, capturedAt: number) => {
    if (status !== 'missing') {
      samples = 0;
      reminded = false;
      return false;
    }
    if (reminded || capturedAt <= last) return false;
    if (!samples || capturedAt - last > maxGapMs) {
      first = capturedAt;
      samples = 0;
    }
    last = capturedAt;
    samples++;
    reminded = samples >= 3 && capturedAt - first >= missingMs;
    return reminded;
  };
}
