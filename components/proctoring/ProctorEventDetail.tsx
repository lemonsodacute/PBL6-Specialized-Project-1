'use client';
import { apiOrigin } from '@/lib/api-origin';
import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { ArrowLeft, CircleCheck, Clock, Eye, List, TriangleAlert } from 'lucide-react';
import { ApiError } from '@/lib/api';
import { Button, LoadingSkeleton, Modal, Select, Textarea } from '@/components/ui';
import { eventDate, eventLabel, proctorApi, severityLabels, statusLabels, type AttemptLock, type ProctorDetail, type ProctorEvent, type ProctorStatus, type StudentTimeline } from '@/lib/proctoring';
import styles from './ProctorConsole.module.css';
import { ProctorEvidence } from './ProctorEvidence';
import { canCorrectObject, objectCorrections, suspectedObjects, type ObjectCorrection } from '@/lib/proctoring';
import { ObjectCorrectionSelect } from './ObjectCorrectionSelect';
const attemptLabels: Record<string,string> = {in_progress:'Đang làm bài',submitted:'Đã nộp',auto_submitted:'Nộp tự động',terminated:'Đã kết thúc',not_started:'Chưa bắt đầu'};

export function SeverityBadge({ event }: { event: ProctorEvent }) {
  return <span className={`${styles.severity} ${styles[event.severity]}`}><span aria-hidden="true">●</span>{severityLabels[event.severity]}</span>;
}

function ReopenPanel({ lock, busy, onReopen }: { lock: AttemptLock; busy: boolean; onReopen: () => void }) {
  const seconds = lock.remaining_seconds_at_lock;
  return <section className={styles.lockPanel} aria-label="Lượt thi tạm khóa">
    <div><strong>Tạm khóa · {lock.warning_count} lần ghi nhận còn tính{lock.threshold !== null && ` / ngưỡng ${Math.max(1, lock.threshold)}`}</strong>
      <p>Khi khóa còn {Math.floor(seconds / 60)} phút {seconds % 60} giây. Bài làm đã lưu được giữ nguyên.</p>
      <p>{lock.reason === 'REVIEW_WARNINGS' ? 'Chọn cảnh báo để xem ảnh. Nếu nhận diện sai, chọn “Bỏ qua” để loại các lần ghi nhận đó. Có thể mở lại khi tổng còn dưới ngưỡng.'
        : lock.reason === 'EXAM_CLOSED' ? 'Đề thi đã đóng.' : lock.reason === 'NO_TIME_LEFT' ? 'Lượt thi đã hết thời gian.'
        : 'Sinh viên được tiếp tục với thời gian còn lại, tối đa đến giờ đóng đề.'}</p>
    </div>
    <Button disabled={busy || !lock.can_reopen} onClick={onReopen}>Mở lại bài thi</Button>
  </section>;
}

function ReviewNotice({ event }: { event: ProctorEvent }) {
  if (event.provider === 'client_screening' && !['CONFIRMED', 'DISMISSED'].includes(event.status))
    return <p className={styles.muted}>Trình duyệt phát hiện, máy chủ chưa xác nhận lại. Cảnh báo này đã tính vào ngưỡng khóa bài, vui lòng xem lại.</p>;
  if (event.provider !== 'local_yolo' || !(event.event_type in suspectedObjects)
      || ['CONFIRMED', 'DISMISSED'].includes(event.status)) return null;
  const reason = event.metadata?.review_reason;
  // Older events in front of the student kept a reason, but they count as well.
  const counted = !reason || (event.metadata?.object_context === 'foreground' && ['low_confidence', 'clipped'].includes(String(reason)));
  if (!counted) {
    const reasons: Record<string, string> = {
      clipped: 'Vật thể bị cắt ở mép ảnh và không nằm ở vị trí sinh viên.',
      background: 'Vùng nhận diện nằm ngoài vị trí sinh viên.',
      ambiguous: 'Hình dạng hoặc vị trí vật thể dễ gây nhầm lẫn.',
      unknown: 'Chưa xác định được vật thể có ở vị trí sinh viên hay không.',
      // Stored on headphone alerts recorded before they shared this policy.
      headphone_review: 'Gọng kính có thể bị nhận nhầm thành tai nghe.',
    };
    return <p className={styles.muted}>{reasons[String(reason)]} Chỉ tính vào ngưỡng khóa bài khi giám thị xác nhận.</p>;
  }
  const cropped = event.evidence?.snapshots?.some(sample => sample.bounding_boxes.some(
    ([x1, y1, x2, y2]) => Math.min(x1, y1, 1 - x2, 1 - y2) <= 0.5 / 640));
  return <p className={styles.muted}>{cropped && 'Khung nhận diện chạm mép ảnh. '}Cảnh báo này đã tính vào ngưỡng khóa bài. Nếu AI nhận nhầm, hãy bỏ qua để không tính nữa.</p>;
}

export function ProctorEventDetail({ id, examId, revision, onClose, onBackToTimeline, onReviewed, onStudent }: { id: string; examId?: string; revision: number; onClose: () => void; onBackToTimeline?: () => void; onReviewed: () => void; onStudent: (attempt: string) => void }) {
  const [detail, setDetail] = useState<ProctorDetail | null>(null), [error, setError] = useState(''), [note, setNote] = useState(''), [busy, setBusy] = useState(false), [retry, setRetry] = useState(0);
  const dirtyNote = useRef(false);
  const [correction, setCorrection] = useState<ObjectCorrection | ''>('');
  useEffect(() => {
    let active = true;
    setError('');
    void proctorApi.detail(id).then(async result => {
      if (!active) return;
      if (examId && result.exam_id !== examId) throw new Error('Event does not belong to this exam');
      if (result.status === 'NEW') {
        try { result = await proctorApi.review(result, 'REVIEWED'); if (active) onReviewed(); }
        catch (cause) { if (!(cause instanceof ApiError && cause.status === 409)) throw cause; result = await proctorApi.detail(id); }
      }
      if (active) { setDetail(result); if (!dirtyNote.current) setNote(result.review_note ?? ''); }
    }).catch(() => { if (active) setError('Không thể tải chi tiết cảnh báo. Vui lòng thử lại.'); });
    return () => { active = false; };
  }, [id, examId, revision, retry, onReviewed]);
  async function decide(status: 'DISMISSED' | 'CONFIRMED', correctedObject?: ObjectCorrection) {
    if (!detail || busy) return;
    setBusy(true); setError('');
    try { setDetail(await proctorApi.review(detail, status, note, correctedObject)); setCorrection(''); dirtyNote.current = false; onReviewed(); }
    catch (cause) { setError(cause instanceof ApiError && cause.status === 409 ? 'Cảnh báo đã được giám thị khác cập nhật. Hãy tải lại trước khi quyết định.' : 'Chưa lưu được quyết định. Vui lòng thử lại.'); }
    finally { setBusy(false); }
  }
  async function reopen() {
    if (!detail || busy) return;
    setBusy(true); setError('');
    try { await proctorApi.reopen(detail.attempt_id, note); setDetail(await proctorApi.detail(id)); onReviewed(); }
    catch { setError('Chưa thể mở lại bài. Hãy kiểm tra số cảnh báo còn tính và giờ kết thúc đề thi, rồi tải lại.'); }
    finally { setBusy(false); }
  }
  return <Modal open title="Chi tiết cảnh báo" size="extra-large" className={styles.eventModal} onClose={onClose}
    headerAction={onBackToTimeline && <Button type="button" size="sm" variant="outline" className={styles.timelineBack} onClick={onBackToTimeline}>
      <ArrowLeft size={17} aria-hidden="true" />Quay lại dòng thời gian
    </Button>}>
    {error && <div className={styles.error} role="alert">{error}<Button variant="outline" onClick={() => setRetry(value => value + 1)}>Tải lại cảnh báo</Button></div>}
    {!detail ? !error && <LoadingSkeleton rows={4} /> : <div className={styles.detail}>
      {detail.is_simulated && <p className={styles.simulation}>Mô phỏng · Sự kiện kiểm thử, tách khỏi cảnh báo thực tế.</p>}
      <div className={styles.eventHeading}><div><h3>{eventLabel(detail)}</h3><p>{detail.student.full_name}{detail.student.student_code ? ` · ${detail.student.student_code}` : ''}</p></div><SeverityBadge event={detail} /></div>
      {!canCorrectObject(detail) && detail.message && detail.message !== eventLabel(detail) && <p>{detail.message}</p>}
      <p className={styles.disclaimer}>Tín hiệu cần giám thị xem xét. Cảnh báo không tự động thay đổi điểm hoặc kết luận vi phạm.</p>
      <dl className={styles.facts}>
        <div><dt>Đề thi</dt><dd>{detail.exam?.title ?? 'Chưa tải được tên đề thi'}</dd></div>
        <div><dt>Thời điểm ghi nhận</dt><dd>{eventDate(detail.occurred_at)}</dd></div>
        <div><dt>Trạng thái</dt><dd>{statusLabels[detail.status]}</dd></div>
        {detail.duration_ms > 0 && <div><dt>Thời lượng quan sát</dt><dd>{(detail.duration_ms / 1000).toLocaleString('vi-VN', { maximumFractionDigits: 1 })} giây</dd></div>}
        {detail.confidence !== null && <div><dt>Độ tin cậy của tín hiệu</dt><dd>{Math.round(Number(detail.confidence) * 100)}%</dd></div>}
        {detail.max_confidence !== null && detail.occurrence_count > 1 && <div><dt>Độ tin cậy cao nhất</dt><dd>{Math.round(Number(detail.max_confidence) * 100)}%</dd></div>}
        <div><dt>Số lần ghi nhận</dt><dd>{detail.occurrence_count}</dd></div>
        <div><dt>Quan sát gần nhất</dt><dd>{eventDate(detail.last_seen)}</dd></div>
      </dl>
      {['BROWSER', 'TAB_SWITCH'].includes(detail.source) && <p className={styles.disclaimer}>Tín hiệu do trình duyệt sinh viên tự báo cáo; đây không phải kết quả nhận diện AI.</p>}
      {detail.source === 'LEGACY' && <p className={styles.disclaimer}>Sự kiện lịch sử từ nguồn cũ, không phải đầu ra của module giám sát mới.</p>}
      <ProctorEvidence key={id} event={detail} />
      <ReviewNotice event={detail} />
      {canCorrectObject(detail) && <section className={styles.detail} aria-label="Báo nhận diện sai">
        <h3>Báo nhận diện sai</h3>
        {detail.metadata?.corrected_object ? <p role="status">Đã hủy lỗi và lưu phản hồi cho AI · {objectCorrections[detail.metadata.corrected_object as ObjectCorrection]}</p> : <>
          <ObjectCorrectionSelect eventType={detail.event_type} value={correction} onChange={setCorrection} disabled={busy} />
          <div><Button variant="outline" disabled={busy || !correction} onClick={() => correction && void decide('DISMISSED', correction)}>Báo sai và hủy lỗi</Button></div>
        </>}
      </section>}
      {!detail.is_simulated && detail.attempt_lock && <section aria-label="Ngưỡng khóa bài"><h3>Ngưỡng khóa bài</h3>
        <p>{detail.attempt_lock.warning_count} cảnh báo còn tính · {detail.attempt_lock.threshold === null ? 'Đề thi chưa bật tự động khóa.' : `Tự động khóa khi đủ ${Math.max(1, detail.attempt_lock.threshold)} cảnh báo AI và trình duyệt.`}</p>
        <p className={styles.muted}>Mở chi tiết chỉ đánh dấu đã xem. “Bỏ qua” loại toàn bộ {detail.occurrence_count} lần ghi nhận của cảnh báo này. “Xác nhận” tính các lần đó vào ngưỡng.</p>
        {detail.attempt_lock.locked_by_policy && <ReopenPanel lock={detail.attempt_lock} busy={busy} onReopen={reopen} />}
        {detail.attempt_lock.status === 'in_progress' && <p role="status">Bài thi đang cho phép làm bài.</p>}
      </section>}
      <details className={styles.technical}><summary>Thông tin nguồn / module</summary><dl className={styles.facts}>
        <div><dt>Nguồn</dt><dd>{detail.source}</dd></div><div><dt>Module</dt><dd>{detail.provider}</dd></div>
        <div><dt>Loại sự kiện</dt><dd>{detail.event_type}</dd></div><div><dt>Máy chủ nhận</dt><dd>{eventDate(detail.received_at)}</dd></div>
        {!!detail.metadata?.model_version && <div><dt>Phiên bản</dt><dd>{String(detail.metadata.model_version)}</dd></div>}
      </dl></details>
      <section><h3>Lịch sử xem xét</h3><ol className={styles.history}>{detail.history.map(item => <li key={item.id}>
        <time dateTime={item.at}>{eventDate(item.at)}</time><div><strong>{item.status ? statusLabels[item.status] : 'Ghi nhận cảnh báo'}</strong>
          {item.actor && <span>{item.actor}</span>}{item.note && <p>{item.note}</p>}</div>
      </li>)}</ol></section>
      <label className={styles.note}>Ghi chú giám thị <span className={styles.muted}>(không bắt buộc)</span><Textarea maxLength={1000} rows={3} value={note} disabled={busy} onChange={event => { dirtyNote.current = true; setNote(event.target.value); }} /></label>
      <div className={styles.detailActions}><Button variant="outline" onClick={() => onStudent(detail.attempt_id)}>Xem cảnh báo của phiên</Button>
        <Button variant="outline" disabled={busy || detail.status === 'DISMISSED'} onClick={() => void decide('DISMISSED')}>Bỏ qua</Button>
        <Button disabled={busy || detail.status === 'CONFIRMED'} onClick={() => void decide('CONFIRMED')}>Xác nhận</Button></div>
    </div>}
  </Modal>;
}

function mergeTimeline(previous: StudentTimeline, next: StudentTimeline): StudentTimeline {
  const byId = new Map([...previous.entries, ...next.entries].map(item => [item.id, item]));
  const entries = [...byId.values()].sort((a, b) => Date.parse(a.at) - Date.parse(b.at) || a.id.localeCompare(b.id));
  return { ...next, entries };
}

const reviewFilters = [
  { status: undefined, count: 'total', Icon: List },
  { status: 'NEW', count: 'new', Icon: Clock },
  { status: 'REVIEWED', count: 'reviewed', Icon: Eye },
  { status: 'CONFIRMED', count: 'confirmed', Icon: TriangleAlert },
  { status: 'DISMISSED', count: 'dismissed', Icon: CircleCheck },
] as const;
const decisionIcons = { NEW: Clock, REVIEWED: Eye, CONFIRMED: TriangleAlert, DISMISSED: CircleCheck };
function DecisionBadge({ status }: { status: ProctorStatus }) {
  const Icon = decisionIcons[status];
  return <span className={styles.decisionBadge}><Icon aria-hidden size={15} />{statusLabels[status]}</span>;
}

export function StudentEventTimeline({ suspended, attemptId, examId, simulated, revision, onClose, onEvent, onCamera, onAttempt, onReopened }: {
  suspended: boolean;
  onReopened: () => void;
  attemptId: string; examId?: string; simulated: boolean; revision: number; onClose: () => void; onEvent: (id: string) => void; onCamera?: (id: string, name: string) => void; onAttempt?: (id: string) => void;
}) {
  const [data, setData] = useState<StudentTimeline | null>(null), [error, setError] = useState(false), [retry, setRetry] = useState(0);
  const [filter, setFilter] = useState<ProctorStatus>();
  const [loadedFilter, setLoadedFilter] = useState<ProctorStatus>();
  const [page,setPage]=useState(1),[loading,setLoading]=useState(false);
  const [reopening, setReopening] = useState(false), [reopenError, setReopenError] = useState('');
  const lock = !simulated && data?.attempt_lock?.locked_by_policy ? data.attempt_lock : null;
  async function reopen() {
    if (!lock?.can_reopen || reopening || loading) return;
    setReopening(true); setReopenError('');
    try {
      await proctorApi.reopen(attemptId, '');
      onReopened();
    } catch (cause) {
      setReopenError(cause instanceof ApiError && cause.code === 'ANOTHER_ATTEMPT_ACTIVE'
        ? 'Sinh viên đang làm một lượt thi khác.' : 'Chưa mở lại được bài. Hãy kiểm tra trạng thái và thời gian của đề.');
      setRetry(value => value + 1);
    } finally { setReopening(false); }
  }
  // An automatic review refreshes the timeline. Keep all pages the user already opened.
  const loadedRevision = useRef<number | null>(null);
  useEffect(() => {
    let active = true;
    setError(false); setLoading(true);
    const append = page > 1 && loadedRevision.current === revision;
    async function loadTimeline() {
      const first = append ? page : 1;
      let result = await proctorApi.timeline(attemptId, simulated, examId, first, filter);
      for (let next = first + 1; active && next <= page && result.truncated; next++) {
        result = mergeTimeline(result, await proctorApi.timeline(attemptId, simulated, examId, next, filter));
      }
      if (!active) return;
      loadedRevision.current = revision;
      setLoadedFilter(filter);
      setData(previous => append && previous ? mergeTimeline(previous, result) : result);
    }
    void loadTimeline().catch(() => { if (active) setError(true); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [attemptId, examId, simulated, revision, retry, page, filter]);
  const entries = loadedFilter === filter ? data?.entries ?? [] : [];
  const watching = data?.status === 'in_progress' && !simulated;
  useEffect(() => {
    if (!watching) return;
    const timer = setInterval(() => { if (document.visibilityState === 'visible') setRetry(value => value + 1); }, 60000);
    return () => clearInterval(timer);
  }, [watching]);
  const root = apiOrigin().replace(/\/$/, '');
  return <Modal open title="Dòng thời gian sinh viên" suspended={suspended} size="extra-large" className={styles.eventModal} onClose={onClose}>
    {error && <div role="alert" className={styles.error}>Không thể tải dòng thời gian.<Button onClick={() => setRetry(value => value + 1)}>Thử lại</Button></div>}
    {!data ? !error && <LoadingSkeleton rows={3} /> : <div className={styles.detail}>
      {examId && <Link className={styles.back} href={`/dashboard/monitor/${examId}${simulated?'?simulation=1':''}`}>← Báo cáo giám sát</Link>}
      <div><h3>{data.student.full_name}</h3><p>{data.student.student_code || 'Chưa có MSSV'}</p></div>
      {data.attempt_number !== undefined && <p><strong>Lần làm thứ {data.attempt_number}</strong></p>}
      {onAttempt && data.attempts && data.attempts.length > 1 && <label className={styles.attemptPicker}>Chọn lần làm của {data.student.full_name}
        <Select value={attemptId} onChange={event => onAttempt(event.target.value)}>
          {data.attempts.map(attempt => <option key={attempt.id} value={attempt.id}>Lần {attempt.attempt_number} · {attemptLabels[attempt.status] || attempt.status} · {eventDate(attempt.submitted_at ?? attempt.started_at ?? '')}</option>)}
        </Select>
      </label>}
      {lock && <ReopenPanel lock={lock} busy={reopening || loading || error} onReopen={reopen} />}
      {reopenError && <p role="alert">{reopenError}</p>}
      <dl className={styles.facts}><div><dt>Trạng thái lượt thi</dt><dd>{lock ? 'Tạm khóa' : attemptLabels[data.status]||data.status}</dd></div><div><dt>Mức cảnh báo cao nhất</dt><dd>{data.summary?.highest_severity?severityLabels[data.summary.highest_severity]:'Không có cảnh báo'}</dd></div><div><dt>Bắt đầu làm bài</dt><dd>{data.started_at?eventDate(data.started_at):'Chưa bắt đầu'}</dd></div><div><dt>{lock ? 'Tạm khóa lúc' : 'Nộp bài'}</dt><dd>{data.submitted_at?eventDate(data.submitted_at):'Chưa nộp'}</dd></div></dl>
      {data.camera_input === 'missing' && <p className={styles.disclaimer} role="status">AI ở máy chủ không nhận được ảnh từ bài thi này trong 3 phút qua. Nguyên nhân có thể là mạng yếu, đóng trang hoặc trình duyệt bị can thiệp. Hãy xem camera hoặc liên hệ sinh viên.</p>}
      {data.gaze_calibrated === false && <p className={styles.disclaimer}>Chưa có mốc nhìn thẳng cho lượt thi này. Hệ thống chưa thể xác định hướng quay đầu hoặc liếc mắt. Nhận diện vật thể hoạt động độc lập.</p>}
      {data.gaze_calibrated === true && <p className={styles.muted}>Đã hiệu chuẩn hướng nhìn cho lượt thi này.</p>}
      {data.summary && <div className={styles.reviewFilters} role="group" aria-label="Lọc cảnh báo theo trạng thái">
        {reviewFilters.map(({status, count, Icon}) => <button type="button" key={count} data-status={status}
          aria-pressed={filter === status} onClick={() => {
            if (filter === status) return;
            loadedRevision.current = null;
            setPage(1);
            setFilter(status);
          }}>
          <Icon aria-hidden size={17} />{status ? statusLabels[status] : 'Tất cả'} <strong>{data.summary![count]}</strong>
        </button>)}
      </div>}
      {loading && <p role="status">Đang tải cảnh báo…</p>}
      {!loading && !error && filter && entries.length === 0 && <p role="status">Không có cảnh báo ở trạng thái “{statusLabels[filter]}”.</p>}
      {!filter && data.total_events===0 && <p>Không có cảnh báo giám sát trong lượt thi này.</p>}
      {simulated && <p className={styles.simulation}>Mô phỏng · Chỉ các cảnh báo kiểm thử.</p>}
      {((data.status === 'in_progress' && onCamera) || data.recording_url) && <div className={styles.detailActions}>
        {data.status === 'in_progress' && onCamera && <Button onClick={() => onCamera(attemptId, data.student.full_name)}>Xem camera realtime</Button>}
        {(data.recordings?.length ? data.recordings : data.recording_url ? [{ url: data.recording_url, uploaded_at: '' }] : []).map((part, index, parts) =>
          <a key={part.url} className="ui-button ui-button-outline" href={root + part.url} target="_blank" rel="noreferrer">
            {parts.length === 1 ? 'Mở video bản ghi' : `Bản ghi ${index + 1} (${eventDate(part.uploaded_at)})`}</a>)}
      </div>}
      <ol className={styles.history}>{entries.map(item => <li key={item.id} data-status={item.event?.status} className={item.event?.has_snapshot ? styles.withImage : undefined}><time dateTime={item.at}>{eventDate(item.at)}</time><div>
        {item.event ? <div className={styles.eventHeading}>
          <DecisionBadge status={item.event.status} />
          <button type="button" className={styles.timelineLink} onClick={() => onEvent(item.event!.id)}>{eventLabel(item.event)}</button></div>
          : <strong>{item.kind === 'review' ? `Giám thị: ${statusLabels[item.status as ProctorStatus] ?? 'Đã xem xét'}` : item.label}</strong>}
        {item.event && (item.event.is_simulated || ['local_yolo','local_gaze'].includes(item.event.provider ?? '')) &&
          <span>{[item.event.is_simulated && 'Mô phỏng', item.event.provider === 'local_yolo' && 'Nhận diện vật thể',
            item.event.provider === 'local_gaze' && 'Theo dõi đầu và mắt'].filter(Boolean).join(' · ')}</span>}
        {item.event && <ReviewNotice event={item.event} />}
        {item.event && canCorrectObject(item.event) && item.event.status !== 'DISMISSED' &&
          <button type="button" className={styles.timelineLink} onClick={() => onEvent(item.event!.id)}>Báo nhận diện sai</button>}
        {item.event && !item.event.has_snapshot && <ProctorEvidence event={item.event} onOpen={onEvent} />}
        {item.event && <span>{severityLabels[item.event.severity]}{item.event.duration_ms>0?` · ${(item.event.duration_ms/1000).toLocaleString('vi-VN')} giây`:''}{item.event.confidence!==null?` · ${Math.round(item.event.confidence*100)}%`:''}{item.event.occurrence_count>1?` · ${item.event.occurrence_count} lần ghi nhận`:''}</span>}
        {item.actor && <span>{item.actor}</span>}{item.note && <p>{item.note}</p>}
        {item.kind === 'review' && item.event_id && <button type="button" className={styles.timelineLink} onClick={() => onEvent(item.event_id!)}>Xem cảnh báo liên quan</button>}
      </div>{item.event?.has_snapshot && <ProctorEvidence event={item.event} onOpen={onEvent} />}</li>)}</ol>
      {loadedFilter === filter && data.truncated && <Button variant="outline" disabled={loading} onClick={()=>setPage(value=>value+1)}>{loading?'Đang tải…':'Xem thêm sự kiện'}</Button>}
    </div>}
  </Modal>;
}
