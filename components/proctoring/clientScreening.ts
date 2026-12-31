import type { FacePreview } from './FaceFrame';

export type ClientProfile = { version: 1; objects: boolean; gaze: boolean };
type Screening = {
  candidate: boolean;
  preview: { boxes?: {class_id: number; bbox: [number, number, number, number]}[];
    reminders?: string[]; phoneReminder?: boolean; objectReminders?: string[]; initializing?: boolean; face?: FacePreview; head?: string; eyes?: string };
};

export function supportedProfile(input?: ClientProfile): input is ClientProfile {
  return input?.version === 1 && typeof input.objects === 'boolean' && typeof input.gaze === 'boolean'
    && (input.objects || input.gaze);
}

// One pending request at most. A hung worker must never silently disable monitoring.
export class ClientScreening {
  private worker = new Worker('/proctor-v1/worker.js?v=9', { name: 'exam-screening' });
  private rejectPending?: () => void;
  private closed = false;
  loaded = false;
  readonly ready: Promise<boolean>;
  private lastCandidate = -Infinity;
  constructor(readonly profile: ClientProfile) {
    this.ready = this.request({ config: profile }, 20000).then(reply => {
      this.loaded = !this.closed && reply?.ready === true;
      return this.loaded;
    }, () => false);
  }
  private request(data: {config?: ClientProfile; bitmap?: ImageBitmap}, timeout: number, onFace?: (face: Screening['preview']) => void) {
    return new Promise<Screening & { ready?: boolean }>((resolve, reject) => {
      const clear = () => { clearTimeout(timer); this.rejectPending = undefined; };
      const fail = () => { clear(); reject(new Error('Screening unavailable')); };
      const timer = setTimeout(fail, timeout);
      this.rejectPending = fail;
      this.worker.onerror = this.worker.onmessageerror = fail;
      this.worker.onmessage = event => {
        if (event.data?.earlyFace) {
          if (!this.closed) onFace?.(event.data.earlyFace);
          return;
        }
        clear();
        if (!event.data || event.data.failed) fail();
        else resolve(event.data);
      };
      try { this.worker.postMessage({ ...data, earlyFace: Boolean(onFace) }, data.bitmap ? [data.bitmap] : []); }
      catch { data.bitmap?.close(); fail(); }
    });
  }
  async inspect(canvas: HTMLCanvasElement, onFace?: (face: Screening['preview']) => void) {
    if (!await this.ready || this.closed) throw new Error('Screening unavailable');
    const bitmap = await createImageBitmap(canvas);
    if (this.closed) { bitmap.close(); throw new Error('Screening closed'); }
    const result = await this.request({ bitmap }, 3000, onFace);
    if (typeof result?.candidate !== 'boolean' || !result.preview) throw new Error('Invalid screening response');
    const now = performance.now();
    if (result.candidate) this.lastCandidate = now;
    // Include a short recovery sequence so server-side temporal filters can
    // distinguish a return to neutral from a dropped connection.
    return { ...result, verify: now - this.lastCandidate <= 1200 };
  }
  close() {
    this.closed = true;
    this.rejectPending?.();
    this.worker.terminate();
  }
}
