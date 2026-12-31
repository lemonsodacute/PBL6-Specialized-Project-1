'use client';

import { useEffect, useState } from 'react';
import { FaceFrame, faceHint } from './FaceFrame';
import { Button, Modal, Select } from '@/components/ui';
import { GazeCalibrationStatus } from './GazeCalibrationStatus';
import type { GazeCalibrationProgress } from './useProctorInput';
import type { DeviceStatus, ExamMedia } from './useExamMedia';

function message(label: string, status: DeviceStatus, ready: boolean) {
  if (ready) return `${label} đã sẵn sàng`;
  if (status === 'requesting') return `Đang kiểm tra ${label.toLowerCase()}...`;
  if (status === 'idle') return `Chưa kiểm tra ${label.toLowerCase()}`;
  if (status === 'unsupported') return `Trình duyệt chưa hỗ trợ ${label.toLowerCase()}. Vui lòng dùng trình duyệt hỗ trợ thiết bị.`;
  return `Chưa thể truy cập ${label.toLowerCase()}. ${status === 'denied' ? `Vui lòng cấp quyền ${label.toLowerCase()} trong trình duyệt.` : 'Vui lòng kiểm tra kết nối thiết bị và thử lại.'}`;
}

// Only the open device dialog needs the meter. Keep audio updates out
// of the exam page so the question list does not rerender with every tick.
function MicrophoneMeter({stream}: {stream: MediaStream | null}) {
  const [level, setLevel] = useState(0);
  useEffect(() => {
    setLevel(0);
    if (!stream?.getAudioTracks().length || typeof AudioContext === 'undefined') return;
    let context: AudioContext | undefined;
    let timer: number | undefined;
    try {
      context = new AudioContext();
      const analyser = context.createAnalyser();
      analyser.fftSize = 256;
      context.createMediaStreamSource(stream).connect(analyser);
      void context.resume().catch(() => undefined);
      const values = new Uint8Array(analyser.frequencyBinCount);
      timer = window.setInterval(() => {
        analyser.getByteTimeDomainData(values);
        const rms = Math.sqrt(values.reduce((sum, value) => sum + ((value - 128) / 128) ** 2, 0) / values.length);
        setLevel(Math.min(100, Math.round(rms * 180)));
      }, 100);
    } catch { /* Meter is optional. Never stop an exam audio track here. */ }
    return () => { window.clearInterval(timer); void context?.close().catch(() => undefined); };
  }, [stream]);
  return <div><div className="mic-meter-label"><span>Âm lượng microphone</span><span>{level}%</span></div><div className="mic-meter" role="meter" aria-label="Âm lượng microphone" aria-valuemin={0} aria-valuemax={100} aria-valuenow={level}><i style={{ width: `${level}%` }} /></div><p className="field-helper">Phòng yên tĩnh có thể hiển thị 0%. Bạn vẫn có thể vào thi khi microphone đã sẵn sàng.</p></div>;
}

export function ExamDeviceSetup({ neutral = null, open, settings = false, autoCheck = false, media, requireVideo, requireAudio, onEnter, onClose, verifying = false, entryError = '' }: {
  neutral?: GazeCalibrationProgress | null; open: boolean; settings?: boolean; autoCheck?: boolean; media: ExamMedia; requireVideo: boolean; requireAudio: boolean; onEnter: () => void; onClose: () => void; verifying?: boolean; entryError?: string;
}) {
  const [ratio, setRatio] = useState(16 / 9);
  const hint = faceHint(neutral?.face);
  const started = (requireVideo && media.cameraStatus !== 'idle') || (requireAudio && media.microphoneStatus !== 'idle');
  return <Modal open={open} size="medium" title={settings ? 'Cài đặt thiết bị' : 'Cài đặt thiết bị trước khi thi'} className="exam-device-modal" onClose={() => { if (!verifying) onClose(); }}>
    <div className="form-stack" data-calibrating={Boolean(neutral)}>
      <p>Đề thi này yêu cầu bật {requireVideo && requireAudio ? 'camera và microphone' : requireVideo ? 'camera' : 'microphone'} để AI hỗ trợ giám sát trong suốt quá trình làm bài.</p>
      {requireVideo && !settings && <p>Khi vào phòng thi, hãy nhìn thẳng vào camera để xác minh khuôn mặt. Giữ đầu ổn định, mở cả hai mắt và để trọn khuôn mặt trong khung khoảng 3 giây. Bạn cần hoàn tất hiệu chuẩn để vào thi.</p>}
      {requireVideo && !settings && <p>Khi có cảnh báo AI, hệ thống lưu ảnh đại diện để giáo viên kiểm tra. Đủ ngưỡng cảnh báo của đề thi sẽ tạm khóa bài. Giáo viên có thể bỏ qua cảnh báo sai và mở lại.</p>}
      {requireVideo && <section aria-label="Trạng thái camera"><h3>Camera</h3><p role="status" className={media.cameraReady ? 'device-ready' : 'device-pending'}>{message('Camera', media.cameraStatus, media.cameraReady)}</p></section>}
      {requireAudio && <section aria-label="Trạng thái microphone"><h3>Microphone</h3><p role="status" className={media.microphoneReady ? 'device-ready' : 'device-pending'}>{message('Microphone', media.microphoneStatus, media.microphoneReady)}</p></section>}
      <div className="form-two-col">
        {requireVideo && media.cameras.length > 1 && <label>Camera<Select disabled={media.busy || verifying} value={media.selectedCamera} onChange={event => void media.acquire(event.target.value, media.selectedMicrophone)}><option value="">Camera mặc định</option>{media.cameras.map(item => <option key={item.deviceId} value={item.deviceId}>{item.label}</option>)}</Select></label>}
        {requireAudio && media.microphones.length > 1 && <label>Microphone<Select disabled={media.busy || verifying} value={media.selectedMicrophone} onChange={event => void media.acquire(media.selectedCamera, event.target.value)}><option value="">Microphone mặc định</option>{media.microphones.map(item => <option key={item.deviceId} value={item.deviceId}>{item.label}</option>)}</Select></label>}
      </div>
      {requireVideo && !settings && !neutral && <label className="identity-consent">
        <input type="checkbox" checked={media.withGlasses} disabled={verifying} onChange={e => media.setWithGlasses(e.target.checked)} />
        <span>Tôi đeo kính · Màn hình sẽ tối đi khi chụp 3 ảnh mới để đối chiếu với thẻ. Không lưu ảnh xác minh hoặc mẫu mới.</span>
      </label>}
      {requireVideo && !settings && !neutral && <p className="field-helper">{media.withGlasses ? 'Đặt camera ngang tầm mắt. Giữ nguồn sáng bên cạnh để hai mắt vẫn rõ khi màn hình tối đi.' : 'Nếu đeo kính, hãy chọn chế độ 3 ảnh ở trên trước khi vào phòng thi.'}</p>}
      {neutral && <GazeCalibrationStatus progress={neutral} />}
      {requireVideo && <div className="exam-device-preview"><video ref={media.attachVideo} autoPlay muted playsInline aria-label="Xem trước camera"
        onLoadedMetadata={({ currentTarget }) => setRatio(currentTarget.videoWidth / currentTarget.videoHeight)} />
        {neutral?.face && <svg className="camera-boxes" viewBox="0 0 256 144" aria-hidden="true">
          <FaceFrame face={neutral.face} ratio={ratio} tone={hint ? 'lost' : neutral.valid_frames ? 'center' : 'away'} />
        </svg>}</div>}
      {open && requireAudio && <MicrophoneMeter stream={media.stream} />}
      {entryError && <p className="form-error" role="alert">{entryError}</p>}
      <div className="modal-actions">{settings && <Button variant="outline" onClick={onClose}>Đóng</Button>}{(!autoCheck || (started && !media.ready && !media.busy)) && <Button variant="outline" disabled={media.busy || verifying} onClick={() => void media.acquire()}>{media.busy ? 'Đang kiểm tra...' : started ? 'Thử lại' : 'Tiếp tục'}</Button>}<Button variant="success" disabled={!media.ready || media.busy || verifying} onClick={onEnter}>{neutral ? 'Đang lấy mốc nhìn thẳng…' : verifying ? 'Đang xác minh danh tính...' : settings ? 'Áp dụng' : entryError ? 'Thử xác minh lại' : 'Vào phòng thi'}</Button></div>
    </div>
  </Modal>;
}
