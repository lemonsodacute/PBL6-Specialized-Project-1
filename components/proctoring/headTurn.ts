import type { FacePreview } from './FaceFrame';

type Side = 'HEAD_LEFT' | 'HEAD_RIGHT';
const holdMs = 2000;
const maxGapMs = 1200;
const eyeGapMs = 600;

// Use the same head direction as the camera widget. Eye tracking may be
// unavailable during a blink or when glasses reflect light. A measured head
// pose is still usable, but a glance alone is never evidence of a head turn.
export function createHeadTurnReminder() {
  let side: Side | undefined;
  let first = 0, last = -Infinity, samples = 0, reminded = false, interrupted = false;
  return (face: FacePreview['status'], head: string | undefined, now: number): Side | undefined => {
    if (now <= last) return;
    if (face === 'missing' || face === 'multiple_faces') {
      side = undefined;
      return;
    }
    if (head !== 'HEAD_LEFT' && head !== 'HEAD_RIGHT') {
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
