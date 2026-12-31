import type { FacePreview } from './FaceFrame';

type HeadDirection = 'HEAD_LEFT' | 'HEAD_RIGHT' | 'HEAD_DOWN';
type EyeSignal = 'GAZE_LEFT' | 'GAZE_RIGHT' | 'GAZE_UP' | 'GAZE_DOWN' | 'EYES_UNCLEAR';

export function createEyeReminder() {
  let current: EyeSignal | undefined;
  let first = 0, last = -Infinity, samples = 0, warned = false;
  return (face: FacePreview['status'], eyes: string | undefined, now: number, head?: string): EyeSignal | undefined => {
    if (now <= last) return;
    // Hidden eyes are part of a turned or lowered head, which has its own alert.
    const turned = head === 'HEAD_LEFT' || head === 'HEAD_RIGHT' || head === 'HEAD_DOWN';
    const signal = face === 'eyes' ? (turned ? undefined : 'EYES_UNCLEAR') : face === 'detected' &&
      (eyes === 'GAZE_LEFT' || eyes === 'GAZE_RIGHT' || eyes === 'GAZE_UP' || eyes === 'GAZE_DOWN')
      ? eyes : undefined;
    if (signal !== current || now - last > 1400) {
      first = now;
      samples = 0;
      warned = false;
      current = signal;
    }
    last = now;
    if (!signal || warned) return;
    samples++;
    if (samples < 3 || now - first < 1000) return;
    warned = true;
    return signal;
  };
}

const holdMs = 2000;
const maxGapMs = 1200;
const eyeGapMs = 600;

// Use the same head direction as the camera widget. Eye tracking may be
// unavailable during a blink or when glasses reflect light. A measured head
// pose is still usable, but a glance alone is never evidence of a head turn.
export function createHeadTurnReminder() {
  let side: HeadDirection | undefined;
  let first = 0, last = -Infinity, samples = 0, reminded = false, interrupted = false;
  return (face: FacePreview['status'], head: string | undefined, now: number): HeadDirection | undefined => {
    if (now <= last) return;
    if (face === 'missing' || face === 'multiple_faces') {
      side = undefined;
      return;
    }
    if (head !== 'HEAD_LEFT' && head !== 'HEAD_RIGHT' && head !== 'HEAD_DOWN') {
      // A short loss of tracking never fires a reminder on its own.
      interrupted = true;
      if (now - last > eyeGapMs || face === 'detected' || (head && face !== 'eyes')) side = undefined;
      return;
    }
    if (interrupted && now - last > eyeGapMs) side = undefined;
    interrupted = false;
    if (head !== side) {
      side = head;
      reminded = false;
      samples = 0;
    }
    if (reminded) return;
    if (!samples || now - last > maxGapMs) {
      first = now;
      samples = 0;
    }
    last = now;
    samples++;
    if (samples < 4 || now - first < holdMs) return;
    reminded = true;
    return side;
  };
}
