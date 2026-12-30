'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { LayoutGrid, TriangleAlert, UserRound, Video, VideoOff } from 'lucide-react';
import { Button, Input, Select } from '@/components/ui';
import { api } from '@/lib/api';
import { readCollection } from '@/lib/collections';
import { getWebRtcIceServers } from '@/lib/dataSource';
import { useMonitorCamera } from './useMonitorCamera';
import styles from './ExamCameraMonitor.module.css';

type Session = { id: string; status: string; camera_input?: 'ok' | 'missing' | null; student: { full_name: string; student_code?: string | null } | null };
type CameraRequest = { id: string; name: string };
const normalize = (value: string) => value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/đ/g, 'd').replace(/Đ/g, 'D').toLocaleLowerCase('vi').trim();

function CameraTile({ session, iceServers, single, onSelect }: { session: Session; iceServers: RTCIceServer[]; single: boolean; onSelect: () => void }) {
  const camera = useMonitorCamera(session.id, iceServers);
  const name = session.student?.full_name ?? 'Sinh viên';
  return <article className={styles.tile} aria-label={`Camera ${name}`} data-camera-attempt={session.id}>
    <div className={styles.stage}>
      <video ref={camera.videoRef} autoPlay muted playsInline aria-label={`Video trực tiếp ${name}`} />
      {camera.status !== 'live' && <div className={styles.placeholder}>
        {camera.status === 'connecting' ? <Video size={28} aria-hidden="true" /> : <VideoOff size={28} aria-hidden="true" />}
        <p>{camera.message}</p>
        {camera.status === 'unavailable' && <Button variant="outline" onClick={camera.retry}>Kết nối lại</Button>}
      </div>}
    </div>
    <div className={styles.identity}>
      <div><h3>{name}</h3><span>{session.student?.student_code || 'Chưa có MSSV'}</span></div>
      {!single && <Button variant="outline" size="sm" onClick={onSelect} aria-label={`Xem riêng ${name}`}>Xem riêng</Button>}
    </div>
    <p className={`${styles.status} ${camera.status === 'live' ? styles.live : ''}`} role="status">
      <span aria-hidden="true" />{camera.status === 'live' ? 'Đang trực tiếp' : camera.status === 'connecting' ? 'Đang kết nối' : 'Chưa có hình ảnh'}
    </p>
    {session.camera_input === 'missing' && <p className={styles.missing} role="status"><TriangleAlert size={14} aria-hidden="true" />AI ở máy chủ không nhận được ảnh trong 3 phút qua. Hãy xem camera hoặc liên hệ sinh viên.</p>}
  </article>;
}

export function ExamCameraMonitor({ examId, revision, request, startWithClass = false }: { startWithClass?: boolean; examId: string; revision: number; request: CameraRequest | null }) {
  const [mode, setMode] = useState<'all' | 'single' | null>(startWithClass ? 'all' : null);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(false), [error, setError] = useState('');
  const [iceServers, setIceServers] = useState<RTCIceServer[] | null>(null), [iceError, setIceError] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const section = useRef<HTMLElement>(null);
  const requestRoster = useRef<(() => void) | null>(null);
  const active = mode !== null;
  const reload = useCallback(() => setRefresh(value => value + 1), []);
  const selectStudent = useCallback((id: string) => {
    setSelectedId(id); setQuery(''); setMode('single');
    section.current?.scrollIntoView({ block: 'start' });
    section.current?.focus({ preventScroll: true });
  }, []);

  useEffect(() => {
    if (!request) return;
    selectStudent(request.id);
  }, [request, selectStudent]);

  useEffect(() => {
    if (!active) return;
    let cancelled = false, running = false, pending = false;
    const load = async () => {
      if (cancelled) return;
      if (running) { pending = true; return; }
      running = true;
      setLoading(true); setError('');
      try {
      const rows = new Map<string, Session>();
      // The alert sidebar is paginated and filtered. Camera modes need the entire active roster.
      for (let page = 1; ; page++) {
        const result = readCollection<Session>(await api.attempts.list(examId, { status: 'in_progress', sort: 'name', page, limit: 100, compact: true }));
        if (cancelled) return;
        const before = rows.size;
        result.data.forEach(row => rows.set(row.id, row));
        if (!result.data.length || rows.size === before || (result.meta?.total !== undefined ? rows.size >= result.meta.total : result.data.length < 100)) break;
      }
      if (!cancelled) setSessions([...rows.values()].filter(row => row.status === 'in_progress'));
      } catch { if (!cancelled) setError('Chưa cập nhật được danh sách camera. Danh sách đã tải vẫn được giữ lại.'); }
      finally {
        running = false;
        if (!cancelled) {
          setLoading(false);
          if (pending) { pending = false; void load(); }
        }
      }
    };
    requestRoster.current = () => { void load(); };
    return () => { cancelled = true; requestRoster.current = null; };
  }, [active, examId]);
  useEffect(() => { if (active) requestRoster.current?.(); }, [active, examId, revision, refresh]);

  useEffect(() => {
    if (!active || iceServers) return;
    let cancelled = false;
    setIceError(false);
    void getWebRtcIceServers().then(value => { if (!cancelled) setIceServers(value); })
      .catch(() => { if (!cancelled) setIceError(true); });
    return () => { cancelled = true; };
  }, [active, iceServers, refresh]);

  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => { if (document.visibilityState === 'visible') reload(); }, 15000);
    const focus = () => reload();
    window.addEventListener('focus', focus);
    return () => { clearInterval(timer); window.removeEventListener('focus', focus); };
  }, [active, reload]);

  const matches = sessions.filter(row => normalize(`${row.student?.full_name ?? ''} ${row.student?.student_code ?? ''}`).includes(normalize(query)));
  const visible = mode === 'all' ? sessions : sessions.filter(row => row.id === selectedId);
  const selected = sessions.find(row => row.id === selectedId);
  return <section ref={section} className={styles.monitor} aria-labelledby="camera-monitor-title" tabIndex={-1}>
    <div className={styles.heading}><div><h2 id="camera-monitor-title">Camera giám sát</h2><p>Chọn cách xem sinh viên đang làm bài trong đề thi này.</p></div>
      {active && <Button variant="outline" onClick={() => { setMode(null); section.current?.focus({ preventScroll: true }); }}>Dừng xem camera</Button>}
    </div>
    <div className={styles.modes} role="group" aria-label="Chế độ xem camera">
      <button type="button" className={styles.mode} aria-pressed={mode === 'all'} onClick={() => { setMode('all'); setQuery(''); }}>
        <LayoutGrid size={24} aria-hidden="true" /><span><strong>Xem đồng thời cả lớp</strong><span>Các ô camera có tên và MSSV, hiển thị cùng lúc.</span></span>
      </button>
      <button type="button" className={styles.mode} aria-pressed={mode === 'single'} onClick={() => setMode('single')}>
        <UserRound size={24} aria-hidden="true" /><span><strong>Xem từng sinh viên</strong><span>Tìm theo tên hoặc MSSV để xem camera lớn.</span></span>
      </button>
    </div>
    {active && <>
      <div className={styles.toolbar}><p role="status">{loading && !sessions.length ? 'Đang tải danh sách sinh viên…' : `${sessions.length} sinh viên đang thi`}{mode === 'all' && ' · Camera không phát âm thanh'}</p>
        <Button variant="outline" size="sm" onClick={reload} disabled={loading}>Làm mới danh sách</Button></div>
      {(error || iceError) && <div className={styles.error} role="alert"><span>{error || 'Chưa tải được kết nối camera.'}</span><Button variant="outline" onClick={reload}>Thử lại</Button></div>}
      {mode === 'single' && <div className={styles.picker}>
        <label htmlFor="camera-student-search">Tìm tên hoặc MSSV<Input id="camera-student-search" type="search" value={query} maxLength={120} placeholder="Ví dụ: Nguyễn An hoặc SV001" onChange={event => setQuery(event.target.value)} /></label>
        <label htmlFor="camera-student-select">Chọn sinh viên<Select id="camera-student-select" value={selectedId} onChange={event => setSelectedId(event.target.value)}>
          <option value="">Chọn tên để xem camera</option>
          {selected && !matches.some(row => row.id === selectedId) && <option value={selected.id}>{selected.student?.full_name ?? 'Sinh viên'} · {selected.student?.student_code ?? 'Chưa có MSSV'}</option>}
          {!selected && selectedId && <option value={selectedId}>{request?.id === selectedId ? request.name : 'Sinh viên đã chọn'} · Không còn đang thi</option>}
          {matches.map(row => <option key={row.id} value={row.id}>{row.student?.full_name ?? 'Sinh viên'} · {row.student?.student_code ?? 'Chưa có MSSV'}</option>)}
        </Select></label>
        {query && !matches.length && <p className={styles.hint}>Không có sinh viên đang thi khớp tên hoặc MSSV này.</p>}
      </div>}
      {!loading && !error && !sessions.length ? <p className={styles.empty}>Chưa có sinh viên đang làm bài trong đề này. Nếu sinh viên đã vào thi, hãy kiểm tra tên đề phía trên.</p>
        : mode === 'single' && !visible.length && <p className={styles.empty}>{selectedId ? 'Sinh viên này không còn đang làm bài. Hãy chọn sinh viên khác.' : 'Chọn sinh viên ở danh sách trên để bắt đầu xem.'}</p>}
      {visible.length > 0 && !iceServers && !iceError && <p className={styles.hint}>Đang chuẩn bị kết nối camera…</p>}
      <div className={`${styles.grid} ${mode === 'single' ? styles.single : ''}`}>
        {iceServers && visible.map(session => <CameraTile key={session.id} session={session} iceServers={iceServers} single={mode === 'single'} onSelect={() => selectStudent(session.id)} />)}
      </div>
    </>}
  </section>;
}
