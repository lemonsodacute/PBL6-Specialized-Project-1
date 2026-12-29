import { captureIdentityPhotos } from '@/components/identity/captureLiveFrame';
import { api } from '@/lib/api';
import { entryMismatchMessage } from '@/lib/identity';
import type { ExamMedia } from './useExamMedia';
import { calibrationProgress, type GazeCalibrationProgress } from './useProctorInput';

// Every camera entry, including a restore, needs a fresh proof and its own
// neutral samples. A successful handoff to the attempt uses this same stream.
export async function verifyCameraEntry(
  examId: string,
  consent: boolean,
  captureFrame: ExamMedia['captureFrame'],
  setNeutral: (progress: GazeCalibrationProgress | null) => void,
  active: () => boolean,
  withGlasses = false,
) {
  const [frame, ...extra] = await captureIdentityPhotos(withGlasses,
    () => captureFrame(true, withGlasses ? 'glasses' : 'identity'), active);
  if (!active()) return;
  if (!frame || (withGlasses && extra.length !== 2)) throw new Error('Hãy chụp lại đủ số ảnh xác minh.');
  const proof = await api.identity.verifyEntry(examId, frame, consent, extra);
  extra.length = 0;
  if (!active()) return;
  if (!proof.verified || proof.status !== 'verified') throw new Error(entryMismatchMessage);
  if (!proof.id) throw new Error('Chưa nhận được xác nhận danh tính. Vui lòng thử lại.');
  if (proof.prepare_gaze !== true) throw new Error('Chưa thể hiệu chuẩn hướng nhìn. Vui lòng báo giám thị.');
  const deadline = performance.now() + 15000;
  setNeutral({ status: 'COLLECTING', valid_frames: 0, required_frames: 15 });
  try {
    while (active() && performance.now() < deadline) {
      const sent = performance.now();
      const sample = await captureFrame(true, 'gaze');
      if (!active()) return;
      const progress = calibrationProgress(await api.identity.sampleEntryGaze(proof.id, sample));
      if (!active()) return;
      if (!progress || ['INCOMPATIBLE', 'UNAVAILABLE'].includes(progress.status)) {
        throw new Error('Chưa nhận được kết quả hướng nhìn. Vui lòng thử lại.');
      }
      setNeutral(progress);
      if (progress.status === 'READY' && progress.valid_frames >= progress.required_frames) return proof.id;
      await new Promise(resolve => setTimeout(resolve, Math.max(0, 200 - (performance.now() - sent))));
    }
    if (active()) throw new Error('Chưa lấy được mốc nhìn thẳng. Hãy giữ đầu ổn định, mở mắt, nhìn vào camera và thử lại.');
  } finally {
    if (active()) setNeutral(null);
  }
}
