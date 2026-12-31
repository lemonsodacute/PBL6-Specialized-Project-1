'use client';

import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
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
  object_smartwatch: 'Vui lòng tháo đồng hồ thông minh khi làm bài.',
  object_laptop: 'Vui lòng cất máy tính xách tay không được phép sử dụng.',
  object_prohibited: 'Vui lòng kiểm tra và cất vật dụng không được phép sử dụng.',
  face_not_detected: 'Vui lòng ngồi trước camera, để khuôn mặt rõ và đủ sáng.',
  person_left_frame: 'Vui lòng trở lại vị trí trước camera.',
  multiple_faces: 'Vui lòng đảm bảo chỉ có bạn trong khung hình.',
  person_in_background: 'Vui lòng đảm bảo chỉ có bạn trong khung hình.',
  eyes_unclear: 'Vui lòng nhìn thẳng vào camera và kiểm tra ánh sáng để thấy rõ mắt.',
  gaze_away: 'Vui lòng tập trung vào màn hình làm bài.',
  gaze_repeated: 'Hệ thống ghi nhận nhiều lượt nhìn lệch ngắn. Vui lòng tập trung vào màn hình làm bài.',
  head_turned: 'Vui lòng quay lại nhìn màn hình làm bài.',
  tab_switch: 'Vui lòng ở lại trang làm bài, không chuyển sang thẻ khác.',
  window_blur: 'Vui lòng quay lại cửa sổ làm bài.',
  devtools_open: 'Không sử dụng phím tắt mở công cụ nhà phát triển trong khi thi.',
  copy: 'Vui lòng không sao chép, cắt hoặc kéo nội dung trong khi làm bài.',
  paste: 'Vui lòng tự nhập câu trả lời, không dán nội dung từ bên ngoài.',
  right_click: 'Vui lòng không sử dụng menu chuột phải trong khi làm bài.',
  fullscreen_exit: 'Vui lòng bật lại chế độ toàn màn hình để tiếp tục.',
  audio_voice_detected: 'Vui lòng giữ yên lặng và kiểm tra âm thanh xung quanh.',
};
const labels: Record<string, string> = { ...eventLabels, devtools_open: 'Phím tắt công cụ nhà phát triển', tab_switch: 'Chuyển thẻ trình duyệt', right_click: 'Nhấp chuột phải' };

type StudentWarning = { key: string; type: string; detail: string; local?: LocalReminder; occurredAt?: string; title?: string; eventId?: string; reported?: boolean };
const localReminders = {
  object_phone: { type: 'object_phone', title: 'Điện thoại xuất hiện liên tục trong khung hình' },
  object_book: { type: 'object_book', title: 'Sách xuất hiện liên tục trong khung hình' },
  object_headphone: { type: 'object_headphone', title: 'Tai nghe xuất hiện liên tục trong khung hình' },
  object_laptop: { type: 'object_laptop', title: 'Máy tính xách tay xuất hiện liên tục trong khung hình' },
  object_smartwatch: { type: 'object_smartwatch', title: 'Đồng hồ thông minh xuất hiện liên tục trong khung hình' },
  person_in_background: { type: 'person_in_background', title: 'Có thêm người trong khung hình' },
  face_not_detected: { type: 'face_not_detected', title: 'Camera không thấy khuôn mặt trong 2 giây' },
  HEAD_LEFT: { type: 'head_turned', title: 'Quay đầu sang trái' },
  HEAD_RIGHT: { type: 'head_turned', title: 'Quay đầu sang phải' },
  HEAD_DOWN: { type: 'head_turned', title: 'Cúi đầu xuống' },
  GAZE_LEFT: { type: 'gaze_away', title: 'Liếc mắt sang trái' },
  GAZE_RIGHT: { type: 'gaze_away', title: 'Liếc mắt sang phải' },
  GAZE_UP: { type: 'gaze_away', title: 'Nhìn lên trên' },
  GAZE_DOWN: { type: 'gaze_away', title: 'Nhìn xuống dưới' },
  EYES_UNCLEAR: { type: 'eyes_unclear', title: 'Chưa thấy rõ mắt' },
};
export type LocalReminder = keyof typeof localReminders;
export const isLocalReminder = (kind: string): kind is LocalReminder => Object.hasOwn(localReminders, kind);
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

export function useStudentWarnings(attemptId: string, enabled: boolean, onLocked: () => void) {
  const pendingRefresh = useRef<(() => void) | null>(null);
  const refreshWarnings = useCallback(() => pendingRefresh.current?.(), []);
  const [serverTotal, setServerTotal] = useState<number | null>(null);
  const mutations = useRef(0);
  const version = useRef(0);
  const activeHints = useRef(new Set<LocalReminder>());
  const beginWarning = useCallback(() => {
    mutations.current++;
    version.current++;
    setServerTotal(value => value === null ? null : value + 1);
  }, []);
  const finishWarning = useCallback(() => {
    mutations.current--;
    version.current++;
    refreshWarnings();
  }, [refreshWarnings]);
  const [stored, setStored] = useState<StoredWarning[]>([]);
  // A local reminder has no event id and never sends a violation. Replace
  // it with the reviewable server record as soon as that record is available.
  const [localHints, setLocalHints] = useState<StudentWarning[]>([]);
  const lastReceipt = useRef(new Map<LocalReminder, { key: string; time: number }>());
  const remindLocally = useCallback((kind: LocalReminder) => {
    const receipt = lastReceipt.current.get(kind);
    if (receipt && performance.now() - receipt.time < 2500) return;
    if (activeHints.current.has(kind)) return;
    activeHints.current.add(kind);
    const key = crypto.randomUUID();
    setLocalHints(current => current.some(item => item.local === kind) ? current : [...current, {
      key, local: kind, ...localReminders[kind],
      detail: 'Đây là cảnh báo trên máy bạn. Chưa có xác nhận từ máy chủ.',
    }]);
    beginWarning();
    const generation = attemptId;
    void apiFetch<{data: {locked: boolean}}>(`/proctoring/sessions/${encodeURIComponent(attemptId)}/reminders`, {
      method: 'POST', body: { kind, external_id: key }, timeoutMs: 8000,
    }).then(({data}) => {
      if (generation === currentAttempt.current && data?.locked) onLocked();
    }).catch(() => {
      if (generation === currentAttempt.current) setUnavailable(true);
    }).finally(() => {
      if (generation === currentAttempt.current) finishWarning();
    });
  }, [attemptId, beginWarning, finishWarning, onLocked]);
  const currentAttempt = useRef(attemptId);
  const [browser, setBrowser] = useState<BrowserWarning[]>([]);
  const [acknowledged, setAcknowledged] = useState<AcknowledgedWarnings | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  useEffect(() => {
    currentAttempt.current = attemptId;
    activeHints.current.clear();
    mutations.current = 0;
    version.current++;
    setServerTotal(null);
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
      const requestedAt = version.current;
      try {
        const result = await apiFetch<{ data: StoredWarning[]; meta?: { warning_count?: number } }>(`/proctoring/sessions/${encodeURIComponent(attemptId)}/warnings`, { cache: 'no-store', timeoutMs: 8000 });
        if (!Array.isArray(result.data)) throw new Error('Invalid student warnings');
        if (!disposed) {
          if (requestedAt === version.current && !mutations.current && typeof result.meta?.warning_count === 'number') {
            setServerTotal(result.meta.warning_count);
          }
          for (const kind of reminderKeys) {
            const event = result.data.find(item => sameIncident(localReminders[kind], item.event_type, item.direction_label));
            if (!event) continue;
            const key = event.id + ':' + event.occurrence_count;
            if (lastReceipt.current.get(kind)?.key !== key) {
              lastReceipt.current.set(kind, { key, time: performance.now() });
              activeHints.current.delete(kind);
              setLocalHints(current => current.filter(item => item.local !== kind));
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
    beginWarning();
    const id = crypto.randomUUID();
    setBrowser(current => [{ id, event_type, delivery: 'pending' as const }, ...current.filter(item => item.event_type !== event_type)].slice(0, 3));
    return id;
  }, [beginWarning]);
  const delivery = useCallback((id: string, value: BrowserWarning['delivery']) => {
    finishWarning();
    setBrowser(current => current.map(item => item.id === id ? { ...item, delivery: value } : item));
  }, [finishWarning]);
  const allWarnings: StudentWarning[] = [
    ...browser.map(item => ({ key: item.id, type: item.event_type, detail: item.delivery === 'sent' ? 'Đã ghi nhận để giáo viên xem xét.' : item.delivery === 'failed' ? 'Chưa gửi được cảnh báo tới máy chủ. Vui lòng kiểm tra kết nối mạng.' : 'Đang gửi cảnh báo tới máy chủ…' })),
    ...stored.map(item => ({ key: `${item.id}:${item.occurrence_count}`, eventId: item.id, reported: item.reported, type: item.event_type, occurredAt: item.occurred_at,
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
    activeHints.current.clear();
    setLocalHints([]);
    if (!pending.length) return;
    setAcknowledged(current => {
      if (!current || current.attemptId !== attemptId) return current;
      return { ...current, keys: [...new Set([...current.keys, ...pending.map(item => item.key)])].slice(-2000) };
    });
  }, [attemptId, pending]);

  const fallback = useDisplayedTotal(attemptId, enabled && serverTotal === null, warnings);
  return { attemptId, warnings, total: serverTotal ?? fallback, refreshWarnings, remindLocally, unavailable: enabled && unavailable, recordBrowser, delivery, acknowledge };
}

type DisplayCounter = {
  total: number;
  seen: string[];
  local: { kind: LocalReminder; time: number }[];
};

function readCounter(key: string): DisplayCounter {
  try {
    const saved = JSON.parse(sessionStorage.getItem(key) ?? 'null');
    if (Number.isSafeInteger(saved?.total) && saved.total >= 0 && Array.isArray(saved.seen)
        && Array.isArray(saved.local) && saved.local.every((entry: DisplayCounter['local'][number]) =>
          entry && reminderKeys.includes(entry.kind) && Number.isFinite(entry.time))) return saved;
  } catch { /* Storage can be unavailable during a private session. */ }
  return { total: 0, seen: [], local: [] };
}

// Count visible alerts, not network requests. A matching server record replaces
// a recent local reminder even if the student already dismissed its dialog.
function useDisplayedTotal(attemptId: string, open: boolean, warnings: StudentWarning[]) {
  const key = `proctoowl:displayed-warnings:${attemptId}`;
  const cache = useRef<{key: string; counter: DisplayCounter} | null>(null);
  const [total, setTotal] = useState(0);
  useLayoutEffect(() => {
    if (!open) return;
    if (cache.current?.key !== key) cache.current = {key, counter: readCounter(key)};
    const counter = cache.current.counter;
    const seen = new Set(counter.seen);
    const now = Date.now();
    let changed = false;
    for (const warning of warnings) {
      if (seen.has(warning.key)) continue;
      changed = true;
      seen.add(warning.key);
      if (warning.eventId) {
        const timestamp = Date.parse(warning.occurredAt ?? '');
        const match = counter.local.findIndex(entry =>
          sameIncident(localReminders[entry.kind], warning.type, warning.title)
          && Math.abs((Number.isFinite(timestamp) ? timestamp : now) - entry.time) <= 15000);
        if (match >= 0) {
          counter.local.splice(match, 1);
          continue;
        }
      }
      if (warning.local) counter.local.push({kind: warning.local, time: now});
      counter.total++;
    }
    if (changed) {
      counter.seen = [...seen].slice(-2000);
      counter.local = counter.local.slice(-100);
      try { sessionStorage.setItem(key, JSON.stringify(counter)); }
      catch { /* Keep counting in memory. */ }
    }
    setTotal(counter.total);
  }, [key, open, warnings]);
  return total;
}

export function StudentWarnings({ state, visible = true }: { state: ReturnType<typeof useStudentWarnings>; visible?: boolean }) {
  const titleId = useId(), descriptionId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const [portalHost, setPortalHost] = useState<HTMLElement | null>(null);
  const open = visible && state.warnings.length > 0 && portalHost !== null;

  const total = state.total;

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
          <strong aria-live="polite">Tổng số cảnh báo: {total}</strong>
          <div id={descriptionId} className={styles.content}>
            {state.warnings.map(item => <div key={item.eventId ?? item.key} className={styles.item}>
              <strong>{item.title ?? labels[item.type] ?? 'Hoạt động cần chú ý'}</strong>
              <p>{guidance[item.type] ?? 'Vui lòng kiểm tra và tuân thủ quy định của bài thi.'}</p>
              <small>{item.detail}</small>
              {item.local && <div className={styles.report}>
                <button className="ui-button ui-button-outline" disabled>Báo giám sát sai</button>
                <small> Có thể báo sai sau khi máy chủ ghi nhận.</small>
              </div>}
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
