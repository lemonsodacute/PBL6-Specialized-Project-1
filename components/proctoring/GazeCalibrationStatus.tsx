'use client';
import { faceHint } from './FaceFrame';
import type { GazeCalibrationProgress } from './useProctorInput';

const messages: Record<GazeCalibrationProgress['status'], string> = {
  COLLECTING: 'Đang hiệu chuẩn hướng nhìn… Vui lòng nhìn thẳng vào camera, giữ đầu tự nhiên và mở hai mắt trong khoảng 3 giây.',
  READY: 'Đã hiệu chuẩn hướng nhìn thành công.',
  NEEDS_NEUTRAL: 'Không thể hiệu chuẩn, vui lòng nhìn thẳng vào camera, mở hai mắt và giữ đầu ổn định.',
  UNAVAILABLE: 'Theo dõi hướng nhìn tạm thời gián đoạn. Hệ thống đang kết nối lại.',
  INCOMPATIBLE: 'Hiệu chuẩn hướng nhìn cần được kiểm tra. Vui lòng báo giám thị.',
};

export function GazeCalibrationStatus({ progress }: { progress: GazeCalibrationProgress | null }) {
  if (!progress) return null;
  const collecting = progress.status === 'COLLECTING' || progress.status === 'NEEDS_NEUTRAL';
  return <div className="gaze-calibration-status" role="status" aria-label="Hiệu chuẩn hướng nhìn" aria-atomic="true"
    style={{ padding: '12px 16px', marginBottom: 12, border: '1px solid var(--border)', borderRadius: 8 }}>
    {messages[progress.status]}
    {collecting && faceHint(progress.face) && <strong className="camera-direction" data-tone="lost">{faceHint(progress.face)}</strong>}
    {collecting && <div aria-live="off">
      <progress value={progress.valid_frames} max={progress.required_frames} aria-label="Số khung hình nhìn thẳng" />{' '}
      {progress.valid_frames}/{progress.required_frames} khung hình hợp lệ. Chỉ theo dõi hướng nhìn sau khi hiệu chuẩn thành công.
    </div>}
  </div>;
}
