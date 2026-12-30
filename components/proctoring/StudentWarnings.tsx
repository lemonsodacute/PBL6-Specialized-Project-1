'use client';

import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { AlertTriangle } from 'lucide-react';
import { useDialogFocus } from '@/components/ui/useDialogFocus';
import { apiFetch } from '@/lib/api';
import { eventLabels, suspectedObjects } from '@/lib/proctoring';
import { ReviewRequestForm } from '@/components/learning/ReviewRequestForm';
import styles from './StudentWarnings.module.css';

type StoredWarning = { id: string; event_type: string; occurred_at: string; occurrence_count: number; type_occurrence_count?: number; direction_label?: string; reported?: boolean; suspected?: boolean };
type BrowserWarning = { id: string; event_type: string; delivery: 'pending' | 'sent' | 'failed' };
const guidance: Record<string, string> = {
  object_phone: 'Vui lòng cất điện thoại khỏi khu vực làm bài.',
  object_book: 'Vui lòng cất sách nếu bài thi không cho phép sử dụng tài liệu.',
  object_headphone: 'Vui lòng tháo tai nghe nếu bài thi không cho phép sử dụng.',
  object_prohibited: 'Vui lòng kiểm tra và cất vật dụng không được phép sử dụng.',
  face_not_detected: 'Vui lòng ngồi trước camera, để khuôn mặt rõ và đủ sáng.',
  person_left_frame: 'Vui lòng trở lại vị trí trước camera.',
  multiple_faces: 'Vui lòng đảm bảo chỉ có bạn trong khung hình.',
  person_in_background: 'Vui lòng đảm bảo chỉ có bạn trong khung hình.',
  gaze_away: 'Vui lòng tập trung vào màn hình làm bài.',
  gaze_repeated: 'Hệ thống ghi nhận nhiều lượt nhìn lệch ngắn. Vui lòng tập trung vào màn hình làm bài.',
  head_turned: 'Vui lòng quay lại nhìn màn hình làm bài.',
  tab_switch: 'Vui lòng ở lại trang làm bài, không chuyển sang thẻ khác.',
  window_blur: 'Vui lòng quay lại cửa sổ làm bài.',
  copy: 'Vui lòng không sao chép nội dung trong khi làm bài.',
  paste: 'Vui lòng tự nhập câu trả lời, không dán nội dung từ bên ngoài.',
  right_click: 'Vui lòng không sử dụng menu chuột phải trong khi làm bài.',
  fullscreen_exit: 'Vui lòng bật lại chế độ toàn màn hình để tiếp tục.',
  audio_voice_detected: 'Vui lòng giữ yên lặng và kiểm tra âm thanh xung quanh.',
};
const labels: Record<string, string> = { ...eventLabels, tab_switch: 'Chuyển thẻ trình duyệt', right_click: 'Nhấp chuột phải' };

type StudentWarning = { key: string; type: string; detail: string; count?: number; title?: string; eventId?: string; reported?: boolean };
const localReminders = {
  object_phone: { type: 'object_phone', title: 'Điện thoại xuất hiện liên tục trong khung hình' },
  face_not_detected: { type: 'face_not_detected', title: 'Camera không thấy khuôn mặt trong 2 giây' },
  HEAD_LEFT: { type: 'head_turned', title: 'Quay đầu sang trái' },
  HEAD_RIGHT: { type: 'head_turned', title: 'Quay đầu sang phải' },
  HEAD_DOWN: { type: 'head_turned', title: 'Cúi đầu xuống' },
  GAZE_DOWN: { type: 'gaze_away', title: 'Nhìn xuống dưới' },
};
export type LocalReminder = keyof typeof localReminders;
const reminderKeys = Object.keys(localReminders) as LocalReminder[];

// Only a receipt for the same direction should replace a local reminder.
function sameIncident(hint: { type: string; title?: string }, type: string, title?: string) {
  const directional = type === 'head_turned' || type === 'gaze_away';
  return type === hint.type && (!directional || title === hint.title);
}
type AcknowledgedWarnings = { attemptId: string; keys: string[] };
const storageKey = (attemptId: string) => `proctoowl:warning-ack:${attemptId}`;

function loadAcknowledgements(attemptId: string): AcknowledgedWarnings {
  const empty = { attemptId, keys: [] };
  try {
    const saved = JSON.parse(sessionStorage.getItem(storageKey(attemptId)) ?? 'null') as Partial<AcknowledgedWarnings> | null;
    if (!saved || saved.attemptId !== attemptId) return empty;
    return {
      attemptId,
      keys: Array.isArray(saved.keys) ? saved.keys.filter((key): key is string => typeof key === 'string').slice(-2000) : [],
    };
  } catch {
    return empty;
  }
}

export function useStudentWarnings(attemptId: string, enabled: boolean) {
  const pendingRefresh = useRef<(() => void) | null>(null);
  const refreshWarnings = useCallback(() => pendingRefresh.current?.(), []);
  const [stored, setStored] = useState<StoredWarning[]>([]);
  // A local reminder has no event id and never sends a violation. Replace
  // it with the reviewable server record as soon as that record is available.
  const [localHints, setLocalHints] = useState<StudentWarning[]>([]);
  const lastReceipt = useRef(new Map<LocalReminder, { key: string; time: number }>());
  const remindLocally = useCallback((kind: LocalReminder) => {
    const receipt = lastReceipt.current.get(kind);
    if (receipt && performance.now() - receipt.time < 2500) return;
    const key = 'local-' + kind;
    setLocalHints(current => current.some(item => item.key === key) ? current : [...current, {
      key, ...localReminders[kind],
      detail: 'Đây là cảnh báo trên máy bạn. Chưa có xác nhận từ máy chủ.',
    }]);
    refreshWarnings();
  }, [refreshWarnings]);
  const [browser, setBrowser] = useState<BrowserWarning[]>([]);
  const [acknowledged, setAcknowledged] = useState<AcknowledgedWarnings | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  useEffect(() => {
    setStored([]); setBrowser([]); setUnavailable(false);
    setLocalHints([]);
    lastReceipt.current.clear();
    setAcknowledged(loadAcknowledgements(attemptId));
  }, [attemptId]);
  useEffect(() => {
    if (!enabled) return;
    let disposed = false, busy = false, queued = false;
    const refresh = async () => {
      if (disposed || busy || document.visibilityState === 'hidden') return;
      busy = true;
      try {
        const result = await apiFetch<{ data: StoredWarning[] }>(`/proctoring/sessions/${encodeURIComponent(attemptId)}/warnings`, { cache: 'no-store', timeoutMs: 8000 });
        if (!Array.isArray(result.data)) throw new Error('Invalid student warnings');
        if (!disposed) {
          for (const kind of reminderKeys) {
            const event = result.data.find(item => sameIncident(localReminders[kind], item.event_type, item.direction_label));
            if (!event) continue;
            const key = event.id + ':' + event.occurrence_count;
            if (lastReceipt.current.get(kind)?.key !== key) {
              lastReceipt.current.set(kind, { key, time: performance.now() });
              setLocalHints(current => current.filter(item => item.key !== 'local-' + kind));
            }
          }
          setStored(result.data);
          setUnavailable(false);
        }
      } catch { if (!disposed) setUnavailable(true); }
      finally {
        busy = false;
        if (queued) { queued = false; void refresh(); }
      }
    };
    pendingRefresh.current = () => {
      if (busy) queued = true;
      else void refresh();
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 2000);
    window.addEventListener('focus', refresh); document.addEventListener('visibilitychange', refresh);
    return () => { disposed = true; pendingRefresh.current = null; clearInterval(timer); window.removeEventListener('focus', refresh); document.removeEventListener('visibilitychange', refresh); };
  }, [attemptId, enabled]);
  useEffect(() => {
    if (acknowledged?.attemptId !== attemptId) return;
    try { sessionStorage.setItem(storageKey(attemptId), JSON.stringify(acknowledged)); }
    catch { /* Warnings still work when browser storage is unavailable. */ }
  }, [attemptId, acknowledged]);

  const recordBrowser = useCallback((event_type: string) => {
    const id = crypto.randomUUID();
    setBrowser(current => [{ id, event_type, delivery: 'pending' as const }, ...current.filter(item => item.event_type !== event_type)].slice(0, 3));
    return id;
  }, []);
  const delivery = useCallback((id: string, value: BrowserWarning['delivery']) => {
    setBrowser(current => current.map(item => item.id === id ? { ...item, delivery: value } : item));
  }, []);
  const allWarnings: StudentWarning[] = [
    ...browser.map(item => ({ key: item.id, type: item.event_type, detail: item.delivery === 'sent' ? 'Đã ghi nhận để giáo viên xem xét.' : item.delivery === 'failed' ? 'Chưa gửi được cảnh báo tới máy chủ. Vui lòng kiểm tra kết nối mạng.' : 'Đang gửi cảnh báo tới máy chủ…' })),
    ...stored.map(item => ({ key: `${item.id}:${item.occurrence_count}`, eventId: item.id, reported: item.reported, type: item.event_type, count: item.type_occurrence_count ?? item.occurrence_count,
      title: item.suspected ? suspectedObjects[item.event_type]?.replace('Camera', 'Đã ghi nhận hình ảnh') :
        ['gaze_away', 'head_turned', 'gaze_repeated'].includes(item.event_type) ? item.direction_label : undefined,
      detail: item.suspected ? 'Đã tính vào số cảnh báo của bài thi. Nếu camera nhận nhầm, hãy báo để giáo viên xem lại.' : 'Đã ghi nhận để giáo viên xem xét.' })),
  ];

  // Every *new recorded incident* may show again, even when the user already
  // acknowledged the previous occurrence of the same type. The backend dedupes
  // continuous camera frames, so this does not create a popup per AI frame.
  // Stable (event ID, occurrence count) acknowledgement survives F5.
  const pending = enabled && acknowledged?.attemptId === attemptId
    ? allWarnings.filter(item => !acknowledged.keys.includes(item.key))
    : [];
  // Preserve separate gaze directions. API rows are newest first: keep the
  // first occurrence rather than letting an older row overwrite its title.
  const grouped = new Map<string, StudentWarning>();
  for (const item of pending) {
    const group = `${item.type}:${item.title ?? ''}`;
    if (!grouped.has(group)) grouped.set(group, item);
  }
  for (const hint of localHints) {
    if (enabled && !pending.some(item => sameIncident(hint, item.type, item.title))) grouped.set(hint.key, hint);
  }
  const warnings = [...grouped.values()];

  const acknowledge = useCallback(() => {
    setLocalHints([]);
    if (!pending.length) return;
    setAcknowledged(current => {
      if (!current || current.attemptId !== attemptId) return current;
      return { ...current, keys: [...new Set([...current.keys, ...pending.map(item => item.key)])].slice(-2000) };
    });
  }, [attemptId, pending]);

  return { attemptId, warnings, refreshWarnings, remindLocally, unavailable: enabled && unavailable, recordBrowser, delivery, acknowledge };
}

export function StudentWarnings({ state, visible = true }: { state: ReturnType<typeof useStudentWarnings>; visible?: boolean }) {
  const titleId = useId(), descriptionId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const [portalHost, setPortalHost] = useState<HTMLElement | null>(null);
  const open = visible && state.warnings.length > 0 && portalHost !== null;

  // The fullscreen target may differ from document.body. Keep the warning in the fullscreen tree.
  useEffect(() => {
    const updateHost = () => {
      const doc = document as Document & { webkitFullscreenElement?: Element };
      const fullscreen = doc.fullscreenElement ?? doc.webkitFullscreenElement;
      setPortalHost(fullscreen && fullscreen !== document.documentElement ? fullscreen as HTMLElement : document.body);
    };
    updateHost();
    document.addEventListener('fullscreenchange', updateHost);
    document.addEventListener('webkitfullscreenchange', updateHost);
    return () => {
      document.removeEventListener('fullscreenchange', updateHost);
      document.removeEventListener('webkitfullscreenchange', updateHost);
    };
  }, []);

  // The dialog traps keyboard focus. Escape deliberately does nothing until acknowledgement.
  useDialogFocus(open, dialogRef, () => {});

  return <>
    {state.unavailable && <p className={styles.connection} role="status">Chưa cập nhật được cảnh báo giám sát. Hệ thống đang thử kết nối lại.</p>}
    {open && portalHost && createPortal(
      <div className={styles.overlay} data-testid="student-warning-overlay">
        <div ref={dialogRef} tabIndex={-1} role="dialog" aria-modal="true" aria-labelledby={titleId} aria-describedby={descriptionId} className={styles.dialog} data-camera-avoid>
          <div className={styles.icon}><AlertTriangle size={28} strokeWidth={2} aria-hidden="true" /></div>
          <h2 id={titleId}>Cảnh báo giám sát</h2>
          <div id={descriptionId} className={styles.content}>
            {state.warnings.map(item => <div key={item.eventId ?? item.key} className={styles.item}>
              <strong>{item.title ?? labels[item.type] ?? 'Hoạt động cần chú ý'}</strong>
              <p>{guidance[item.type] ?? 'Vui lòng kiểm tra và tuân thủ quy định của bài thi.'}</p>
              <small>{item.count ? `Số lần ghi nhận: ${item.count} · ` : ''}{item.detail}</small>
              {item.eventId && <div className={styles.report}>{item.reported ? <p role="status">Đã gửi báo cáo cho giảng viên.</p> :
                <ReviewRequestForm kind="PROCTOR" duringExam attemptId={state.attemptId} eventId={item.eventId} />}</div>}
            </div>)}
          </div>
          <p className={styles.note}>Đây là tín hiệu cần giáo viên xem xét, chưa phải kết luận gian lận.</p>
          <button className={styles.confirm} type="button" onClick={state.acknowledge}>Đã hiểu, tiếp tục làm bài</button>
        </div>
      </div>,
      portalHost
    )}
  </>;
}
