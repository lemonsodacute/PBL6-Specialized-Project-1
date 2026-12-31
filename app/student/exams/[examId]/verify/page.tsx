'use client';

import { Check, ArrowLeft } from 'lucide-react';
import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { Badge, Button, Card, LoadingSkeleton, PageHeader } from '@/components/ui';
import { CameraPreview, CapturedImage } from '@/components/identity/CameraPreview';
import { captureIdentityPhotos } from '@/components/identity/captureLiveFrame';
import { useIdentityCamera } from '@/components/identity/useIdentityCamera';
import { useExamMedia } from '@/components/proctoring/useExamMedia';
import { verifyCameraEntry } from '@/components/proctoring/verifyCameraEntry';
import type { GazeCalibrationProgress } from '@/components/proctoring/useProctorInput';
import { ExamDeviceSetup } from '@/components/proctoring/ExamDeviceSetup';
import { api, ApiError } from '@/lib/api';
import { identityError } from '@/lib/identity';
import type { CardStatus } from '@/lib/student-card';
import { formatCalendarDateTime } from '@/lib/calendar-date';

type ExamSettings = { require_seb?: boolean; seb_verified?: boolean; seb_config?: string; entry_blocked_reason?: string | null; server_time?: string; title: string; require_camera: boolean; require_mic?: boolean; start_time?: string; end_time?: string; duration_minutes?: number };
const steps = ['Thiết bị', 'Xác minh khuôn mặt', 'Vào bài thi'];

export default function VerifyExamPage() {
  const { examId } = useParams<{ examId: string }>();
  const router = useRouter();
  const camera = useIdentityCamera();
  const [exam, setExam] = useState<ExamSettings | null>(null);
  const [identity, setIdentity] = useState<CardStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [step, setStep] = useState(0);
  const [consent, setConsent] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const working = useRef(false);
  const [verified, setVerified] = useState(false);
  const [frames, setFrames] = useState<Blob[]>([]);
  const image = frames[0];
  const [neutral, setNeutral] = useState<GazeCalibrationProgress | null>(null);
  const active = useRef(false);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);
  const [devicesOpen, setDevicesOpen] = useState(false);
  const media = useExamMedia(Boolean(exam?.require_camera), Boolean(exam?.require_mic));

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const response = await api.exams.get(examId);
      const settings = ((response as { data?: ExamSettings }).data ?? response) as ExamSettings;
      const status = (!settings.require_seb || settings.seb_verified) && settings.require_camera && !settings.entry_blocked_reason ? await api.studentCard.status() : null;
      setExam(settings);
      setIdentity(status);
    } catch (cause) { setError(identityError(cause)); }
    finally { setLoading(false); }
  }, [examId]);
  useEffect(() => { void load(); }, [load]);

  // Calendar and bookmarked links can point directly here before the exam opens.
  // Use the server's clock, even when the student's machine is set incorrectly.
  useEffect(() => {
    if (!exam?.entry_blocked_reason || !exam.start_time || !exam.server_time) return;
    const delay = Date.parse(exam.start_time) - Date.parse(exam.server_time);
    if (!(delay > 0) || delay > 2147483000) return;
    const timer = window.setTimeout(() => void load(), delay + 250);
    return () => window.clearTimeout(timer);
  }, [exam, load]);

  function handleWindowError(cause: unknown) {
    if (!(cause instanceof ApiError) || cause.code !== 'EXAM_NOT_AVAILABLE') return false;
    camera.stop();
    media.stopStream();
    setDevicesOpen(false);
    setVerified(false);
    setFrames([]);
    setConsent(false);
    setStep(0);
    setExam(current => current && { ...current, entry_blocked_reason: cause.message, server_time: undefined });
    return true;
  }

  async function checkDevices() {
    if (!exam || working.current) return;
    working.current = true;
    setBusy(true);
    setError('');
    try {
      if (exam.require_camera) {
        if (await camera.open(Boolean(exam.require_mic))) setStep(1);
      } else {
        if (exam.require_mic) {
          if (!navigator.mediaDevices?.getUserMedia) throw new Error('Hãy dùng HTTPS hoặc localhost để cấp quyền microphone.');
          const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
          stream.getTracks().forEach(track => track.stop());
        }
        setStep(2);
      }
    } catch { setError('Không thể mở microphone. Hãy kiểm tra thiết bị và cấp quyền truy cập rồi thử lại.'); }
    finally { working.current = false; setBusy(false); }
  }

  async function capture() {
    if (working.current) return;
    working.current = true;
    setBusy(true);
    setError('');
    setVerified(false);
    setFrames([]);
    try {
      const samples = await captureIdentityPhotos(media.withGlasses, () => camera.capture(media.withGlasses), () => active.current);
      if (active.current) setFrames(samples);
    }
    catch (cause) { setError(identityError(cause)); }
    finally { working.current = false; setBusy(false); }
  }

  async function verify() {
    if (!image || !consent || working.current) return;
    working.current = true;
    setBusy(true);
    setError('');
    setVerified(false);
    try {
      const result = await api.identity.verify(examId, image, consent, frames.slice(1));
      if (result.verified && result.status === 'verified') {
        setVerified(true);
        setStep(2);
        camera.stop();
      } else {
        setFrames([]);
        setConsent(false);
        setError(media.withGlasses
          ? 'Ảnh chưa khớp với thẻ. Đặt camera ngang mắt, chiếu sáng từ bên cạnh và chỉnh góc màn hình để hai mắt không bị lóa.'
          : result.message + ' Nếu đang đeo kính, chọn “Tôi đeo kính” rồi chụp lại 3 ảnh.');
      }
    } catch (cause) {
      if (handleWindowError(cause)) return;
      if (cause instanceof ApiError && ['REFERENCE_CHANGED', 'REFERENCE_REQUIRED', 'PROFILE_NOT_VERIFIED'].includes(cause.code ?? '')) {
        camera.stop(); setStep(0); setFrames([]); setConsent(false); void load();
      }
      setError(identityError(cause));
    } finally {
      if (media.withGlasses) setFrames([]);
      working.current = false; setBusy(false);
    }
  }

  function beginExam() {
    if (!exam || busy || media.busy || working.current) return;
    if (!exam.require_camera && !exam.require_mic) {
      void startAttempt();
      return;
    }
    setDevicesOpen(true);
    void media.acquire();
  }

  async function startAttempt() {
    if (!exam || (exam.require_camera && !verified) || working.current) return;
    if ((exam.require_camera || exam.require_mic) && !media.ready) return;
    working.current = true;
    setBusy(true);
    setError('');
    try {
      let entryId: string | undefined;
      if (exam.require_camera) {
        // Always capture here; never reuse the initial verification preview/blob.
        entryId = await verifyCameraEntry(examId, consent, media.captureFrame, setNeutral, () => active.current, media.withGlasses);
        if (!entryId || !active.current) return;
        if (!media.hasRequiredTracks()) throw new Error('Thiết bị đã ngắt kết nối. Vui lòng kiểm tra lại.');
      }
      const response = await api.attempts.start(examId, entryId) as { id?: string; data?: { id?: string } };
      const attemptId = response.data?.id ?? response.id;
      if (!attemptId) throw new Error('Không nhận được mã lượt thi. Vui lòng thử lại.');
      camera.stop();
      media.transferToAttempt(attemptId);
      router.push(`/student/attempts/${attemptId}`);
    } catch (cause) {
      if (handleWindowError(cause)) return;
      if (cause instanceof ApiError && ['IDENTITY_VERIFICATION_REQUIRED', 'REFERENCE_CHANGED', 'REFERENCE_REQUIRED', 'PROFILE_NOT_VERIFIED'].includes(cause.code ?? '')) {
        setVerified(false);
        setFrames([]);
        setConsent(false);
        setStep(0);
        setDevicesOpen(false);
        media.stopStream();
        camera.stop();
        void load();
      }
      setError(identityError(cause));
    } finally { working.current = false; setBusy(false); setNeutral(null); }
  }

  if (loading) return <div className="workspace-page verify-page"><LoadingSkeleton rows={4} /></div>;
  if (!exam) return <div className="workspace-page verify-page"><Card><p className="form-error" role="alert">{error}</p><Button variant="warning" onClick={() => void load()}>Thử lại</Button><p><Link href="/student/exams">Quay lại danh sách đề thi</Link></p></Card></div>;
  if (exam.entry_blocked_reason) return <div className="workspace-page verify-page">
    <PageHeader mode="context" context="Lịch thi" title={exam.title} />
    <Card>
      <h2 role="status">{exam.entry_blocked_reason}</h2>
      <p>Mở đề lúc {formatCalendarDateTime(exam.start_time)}<br />Đóng đề lúc {formatCalendarDateTime(exam.end_time)}</p>
      {error && <p role="alert">{error}</p>}
      <Button onClick={() => void load()}>Kiểm tra lại giờ thi</Button>
      <p><Link href="/student/exams">Quay lại danh sách đề thi</Link></p>
    </Card>
  </div>;
  if (exam.require_seb && !exam.seb_verified) {
    const config = exam.seb_config;
    return <div className="workspace-page verify-page">
      <PageHeader mode="context" context="Phòng thi an toàn" title={exam.title} />
      <Card className="verify-card">
        <h2>Đề thi yêu cầu Safe Exam Browser</h2>
        <p>Tải cấu hình của đề, mở tệp .seb rồi đăng nhập lại bằng tài khoản sinh viên trong SEB.</p>
        <p>Nếu bạn đã bắt đầu làm bài, thời gian vẫn tiếp tục chạy.</p>
        {config ? <a className="ui-button ui-button-primary" download={`ProctoOwl-${examId}.seb`}
          href={`data:application/seb;base64,${config}`}>Tải cấu hình mở phòng thi (.seb)</a>
          : <p role="alert">Chưa tải được cấu hình thi. Vui lòng liên hệ giảng viên.</p>}
        <p><a href="https://safeexambrowser.org/download_en.html" target="_blank" rel="noopener noreferrer">Tải Safe Exam Browser</a></p>
        <p>Nếu đang dùng SEB, hãy đóng phiên cũ và mở lại tệp mới nhất của đúng đề thi.</p>
        <Link href="/student/exams">Quay lại danh sách đề thi</Link>
      </Card>
    </div>;
  }
  const profileLink = '/student/profile';
  const identityReady = identity?.identity_profile_status === 'VERIFIED' && identity.has_reference;

  return <div className="workspace-page verify-page">
    <PageHeader mode="context" context={exam?.title??'Trước khi thi'}  title="Xác minh danh tính"  actions={<Badge tone="info">Bước {step + 1}/{steps.length}</Badge>} />
    <p className="verify-exam-name">Đề thi: <strong>{exam.title}</strong></p>
    <Card><p>Thời gian mở: {formatCalendarDateTime(exam.start_time)}<br />Hạn làm bài: {formatCalendarDateTime(exam.end_time)}<br />Thời lượng làm bài: {exam.duration_minutes !== undefined ? `${exam.duration_minutes} phút` : 'Chưa có thông tin'}</p></Card>
    <ol className="verify-steps">{steps.map((label, index) => <li className={index <= step ? 'active' : ''} aria-current={index === step ? 'step' : undefined} key={label}>{index + 1}. {index === 1 && !exam.require_camera ? 'Không yêu cầu khuôn mặt' : label}</li>)}</ol>
    <div className="verify-grid"><Card borderRole="users" className="verify-card">
      {exam.require_camera && identityReady && step < 2 && <CameraPreview camera={camera} hint="Nhìn thẳng và giữ khuôn mặt ở giữa khung." />}
      {step === 0 && <><h2>Kiểm tra thiết bị</h2><p>{exam.require_camera ? `Bài thi yêu cầu camera${exam.require_mic ? ' và microphone' : ''}. Hãy chuẩn bị nơi đủ sáng và chỉ một người trước camera.` : exam.require_mic ? 'Bài thi yêu cầu microphone. Hãy cấp quyền để tiếp tục.' : 'Bài thi này không yêu cầu camera, microphone hoặc xác minh khuôn mặt.'}</p>
        {exam.require_camera && !identityReady ? <div className="identity-message warning"><strong>{identity?.identity_profile_status !== 'VERIFIED' ? 'Hồ sơ sinh viên của bạn chưa được xác nhận.' : 'Bạn chưa thiết lập ảnh định danh.'}</strong><p>Vui lòng cập nhật ảnh thẻ sinh viên trong Hồ sơ trước khi tham gia bài thi.</p><Link href={profileLink}>Đi đến Hồ sơ</Link></div> : <Button disabled={busy || camera.state === 'opening'} onClick={() => void checkDevices()}>{busy ? 'Đang kiểm tra…' : exam.require_camera || exam.require_mic ? 'Kiểm tra thiết bị' : 'Tiếp tục'}</Button>}</>}
      {step === 1 && <><h2>Xác minh khuôn mặt</h2><p>Nhìn thẳng, giữ mặt ở giữa khung hình và giữ yên khi chụp. Nếu đeo kính, hãy chỉnh góc màn hình để hai mắt không bị lóa.</p>
        <label className="identity-consent"><input type="checkbox" checked={media.withGlasses} disabled={busy} onChange={e => {
          media.setWithGlasses(e.target.checked); setFrames([]); setConsent(false); setError('');
        }} /><span>Tôi đeo kính · Màn hình sẽ tối đi khi chụp 3 ảnh để giảm phản chiếu. Không lưu ảnh xác minh hoặc mẫu mới.</span></label>
        <div className="identity-actions"><Button variant="outline" disabled={busy || camera.state === 'opening'} onClick={() => void camera.open(Boolean(exam.require_mic))}>{camera.state === 'on' ? 'Mở lại camera' : 'Mở camera'}</Button><Button variant={image ? 'warning' : 'primary'} disabled={busy || !camera.ready || camera.state !== 'on'} onClick={() => void capture()}>{image ? 'Chụp lại' : media.withGlasses ? 'Chụp 3 ảnh' : 'Chụp ảnh'}</Button></div>
        {image && <div className="identity-trial-preview"><div style={{display:'flex',gap:8}}>{frames.map((frame,i) => <div key={i} style={{minWidth:0}}><CapturedImage image={frame} alt={media.withGlasses ? 'Ảnh xác minh ' + (i+1) : 'Ảnh khuôn mặt để xác minh trước bài thi'} /></div>)}</div><p>Ảnh sẽ được đối chiếu với ảnh định danh từ thẻ sinh viên đã xác nhận.</p></div>}
        <label className="identity-consent"><input type="checkbox" checked={consent} disabled={busy} onChange={event => setConsent(event.target.checked)} /><span>Tôi đồng ý sử dụng {media.withGlasses ? '3 ảnh này' : 'ảnh này'} để xác minh khuôn mặt cho bài thi.</span></label><Button variant="success" disabled={busy || !image || !consent} onClick={() => void verify()}>{busy ? 'Đang xử lý…' : 'Xác minh khuôn mặt'}</Button><Link href={profileLink}>Cập nhật ảnh định danh trong Hồ sơ</Link></>}
      {step === 2 && <><div className="identity-complete-icon" aria-hidden="true"><Check className="inline-icon" aria-hidden="true" /></div><h2>{verified ? 'Xác minh danh tính thành công' : 'Sẵn sàng vào bài'}</h2><p>Hoàn tất xác nhận thiết bị trước khi vào bài. {exam.require_camera ? 'Camera sẽ chụp ảnh mới để xác minh lại ngay khi bạn vào phòng thi. ' : ''}Thời gian làm bài chỉ bắt đầu sau khi các kiểm tra bắt buộc thành công.</p><Button variant="success" disabled={busy || (exam.require_camera && !verified)} onClick={beginExam}>{busy ? 'Đang xác minh danh tính...' : 'Bắt đầu làm bài'}</Button></>}
      {!devicesOpen && (error || camera.error) && <div className="identity-message error" role="alert">{error || camera.error}</div>}
    </Card><Card className="verify-guide">
      <h2>Hướng dẫn chuẩn bị</h2>
      {exam.require_camera ? <ol>
        <li><strong>Chọn nơi đủ sáng</strong>Ánh sáng chiếu đều lên mặt, tránh ngồi ngược sáng.</li>
        <li><strong>Nhìn thẳng vào camera</strong>Giữ toàn bộ khuôn mặt trong khung và chờ hình ảnh rõ nét.</li>
        <li><strong>Chỉ một người trong khung</strong>Đảm bảo không có người khác phía sau bạn.</li>
      </ol> : <p>Bài thi này không yêu cầu xác minh khuôn mặt. Hoàn tất bước kiểm tra thiết bị để tiếp tục.</p>}
      {exam.require_mic && <p>Bài thi yêu cầu microphone. Hãy cấp quyền khi trình duyệt hỏi.</p>}
      <p>Bạn chỉ vào bài thi sau khi hoàn tất các bước được yêu cầu.</p>
    </Card></div><ExamDeviceSetup autoCheck neutral={neutral} open={devicesOpen} media={media} requireVideo={exam.require_camera} requireAudio={Boolean(exam.require_mic)} verifying={busy} entryError={error} onEnter={() => void startAttempt()} onClose={() => { media.stopStream(); setDevicesOpen(false); }} /><p className="identity-return"><Link href="/student/exams"><ArrowLeft className="inline-icon" aria-hidden="true" /> Quay lại danh sách đề thi</Link></p>
  </div>;
}
