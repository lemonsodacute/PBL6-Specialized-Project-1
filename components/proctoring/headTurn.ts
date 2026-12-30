import type { FacePreview } from './FaceFrame';

type HeadDirection = 'HEAD_LEFT' | 'HEAD_RIGHT' | 'HEAD_DOWN';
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

// Keep eye time separate from head time. A brief blink may interrupt the
// samples but only a fresh, open-eye observation can raise a reminder.
export function createGazeDownReminder() {
  let first = 0, last = -Infinity, count = 0, shown = false, blink = false;
  return (face: FacePreview['status'], eyes: string | undefined, now: number) => {
    if (now <= last) return false;
    if (face === 'eyes' && now - last <= eyeGapMs) {
      blink = true;
      return false;
    }
    if (face !== 'detected' || eyes !== 'GAZE_DOWN') {
      count = 0;
      shown = blink = false;
      return false;
    }
    if (shown) return false;
    if (!count || now - last > (blink ? eyeGapMs : maxGapMs)) {
      first = now;
      count = 0;
    }
    blink = false;
    last = now;
    shown = ++count >= 4 && now - first >= holdMs;
    return shown;
  };
}
