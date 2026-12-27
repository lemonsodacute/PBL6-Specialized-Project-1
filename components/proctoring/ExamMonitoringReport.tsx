'use client';
import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { ArrowLeft, ChevronRight, CircleCheck, CircleMinus, Eye, Info, RefreshCw, Search, ShieldAlert, TriangleAlert, UsersRound } from 'lucide-react';
import { AttemptStatusBadge, Button, Card, EmptyState, Input, LoadingSkeleton, Select } from '@/components/ui';
import { eventDate, eventLabels, proctorApi, severityLabels, type ProctorReport } from '@/lib/proctoring';
import { useProctorRealtime } from './ProctoringProvider';
import { ProctorEventDetail, StudentEventTimeline } from './ProctorEventDetail';
import styles from './ExamMonitoringReport.module.css';

function initials(name: string) {
  const parts = name.trim().split(/\s+/);
  return parts.slice(-2).map(part => part[0]).join('').toLocaleUpperCase('vi');
}

export function ExamMonitoringReport({ examId, attemptId }: { examId: string; attemptId?: string }) {
  const router = useRouter(), search = useSearchParams(), realtime = useProctorRealtime();
  const simulated = search.get('simulation') === '1', studentId = search.get('student_id') || undefined;
  const params = new URLSearchParams();
  if (simulated) params.set('simulation', '1');
  if (search.get('view') === 'report') params.set('view', 'report');
  if (studentId) params.set('student_id', studentId);
  const scope = params.size ? '?' + params.toString() : '';
  const [data, setData] = useState<ProctorReport | null>(null), [error, setError] = useState('');
  const [query, setQuery] = useState(''), [term, setTerm] = useState(''), [filter, setFilter] = useState('all'), [severity, setSeverity] = useState(''), [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0), [loading, setLoading] = useState(true);
  const [event, setEvent] = useState<string | null>(search.get('event'));
  const refresh = useCallback(() => setRevision(value => value + 1), []);
  useEffect(() => { const timer = setTimeout(() => { setTerm(query); setPage(1); }, 250); return () => clearTimeout(timer); }, [query]);
  useEffect(() => { setEvent(search.get('event')); }, [search]);
  useEffect(() => {
    let live = true; setLoading(true); setError('');
    void proctorApi.report(examId, simulated, { q: term, alert_filter: filter, severity, page, student_id: studentId }).then(result => {
      if (!result.exam || !Array.isArray(result.attempts)) throw new Error('Invalid report');
      if (live) setData(result);
    }).catch(() => { if (live) setError('Không tải được báo cáo giám sát hoặc bạn không có quyền xem đề thi này.'); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [examId, simulated, term, filter, severity, page, revision, realtime.revision, studentId]);
  const root = `/dashboard/monitor/${examId}`;
  const closeDetail = () => { setEvent(null); router.replace(root + scope); };
  const closeEvent = () => { setEvent(null); if (!attemptId) router.replace(root + scope); };
  const student = (id: string) => { setEvent(null); router.push(`${root}/${id}${scope}`); };
  const ended = data?.exam.status === 'closed' || (data && Date.now() >= Date.parse(data.exam.end_time));
  const metrics = data ? [
    ['Sinh viên tham gia', data.participating_students, 'blue', UsersRound],
    ['Sinh viên có cảnh báo', data.students_with_alerts, 'amber', TriangleAlert],
    ['Tổng cảnh báo', data.summary.total, 'brand', ShieldAlert],
    ['Cảnh báo chưa xem', data.summary.new, 'amber', Eye],
    ['Đã xác nhận', data.summary.confirmed, 'green', CircleCheck],
    ['Đã bỏ qua', data.summary.dismissed, 'neutral', CircleMinus],
    ['Mức cao / nghiêm trọng', data.summary.high_priority, 'red', TriangleAlert],
  ] as const : [];
  return <div className={`workspace-page ${styles.page}`}>
    <div className={styles.intro}>
      <Link className={styles.back} href="/dashboard/monitor"><ArrowLeft size={16} aria-hidden="true"/>Quay lại Giám sát</Link>
      <header className={styles.header}>
        <h1>Báo cáo giám sát</h1>
        {data && <div className={styles.examTitle}>
          <p>{data.exam_title}</p>
          <span className={`${styles.chip} ${ended ? styles.neutral : styles.green}`}>{ended ? 'Đã kết thúc' : 'Trong thời gian mở đề'}</span>
        </div>}
      </header>
    </div>
    {simulated && <p className={styles.notice}>Mô phỏng · Số liệu kiểm thử riêng, không thuộc cảnh báo thực tế.</p>}
    {error && <Card role="alert"><p>{error}</p><Button variant="outline" onClick={refresh}>Thử lại</Button></Card>}
    {!data && loading && <LoadingSkeleton rows={5}/>}
    {data && !error && <>
      <section className={`${styles.panel} ${styles.context}`} aria-label="Thông tin đề thi">
        <dl className={styles.facts}>
          <div><dt>Giảng viên</dt><dd>{data.exam.teacher_name || '—'}</dd></div>
          <div><dt>Mở đề</dt><dd>{eventDate(data.exam.start_time)}</dd></div>
          <div><dt>Đóng đề</dt><dd>{eventDate(data.exam.end_time)}</dd></div>
          <div><dt>Thời gian làm bài</dt><dd>{data.exam.duration_minutes} phút</dd></div>
        </dl>
        <dl className={styles.classes}>
          <dt>Lớp học</dt>
          <dd>{data.exam.classes.length ? data.exam.classes.map(item => <span className={styles.chip} key={item.id}>{item.name}</span>) : 'Giao trực tiếp cho sinh viên'}</dd>
        </dl>
      </section>
      <dl className={styles.metrics} aria-label="Tổng quan cảnh báo">
        {metrics.map(([label, value, tone, Icon]) => (
          <div key={label} className={styles[tone]}>
            <dt><Icon size={15} aria-hidden="true"/>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {data.summary.total > 0 && <section className={styles.panel} aria-labelledby="monitor-distribution-title">
        <div className={styles.sectionHeading}>
          <h2 id="monitor-distribution-title">Phân bố cảnh báo</h2>
          <span>{data.types.length} loại cảnh báo</span>
        </div>
        <ul className={styles.breakdown}>{data.types.map(item => {
          const share = Math.min(100, item.count / data.summary.total * 100);
          return <li key={item.event_type}>
            <span>{eventLabels[item.event_type] || item.event_type}</span>
            <span className={styles.track} aria-hidden="true"><span style={{ width: `${share}%` }}/></span>
            <span className={styles.distributionCount}><strong>{item.count}</strong> <small>{Math.round(share)}%</small></span>
          </li>;
        })}</ul>
      </section>}
      {data.total_attempts === 0 ? <Card><EmptyState title="Chưa có lượt làm bài cho đề thi này.">Báo cáo sẽ xuất hiện khi có phiên thi được lưu.</EmptyState></Card> : <>
        {data.summary.total === 0 && <Card borderRole="success"><EmptyState title="Không có cảnh báo giám sát.">Không có sự kiện bất thường được ghi nhận trong các phiên thi này.</EmptyState></Card>}
        <section className={styles.panel} aria-labelledby="monitor-students-title" aria-busy={loading}>
          <div className={styles.sectionHeading}>
            <h2 id="monitor-students-title">{studentId ? 'Lịch sử giám sát sinh viên' : 'Danh sách sinh viên'}</h2>
            <span>{studentId ? data.attempts[0]?.student.full_name : `${data.total_attempts} lượt làm bài`}</span>
          </div>
          <div className={styles.filters} role="search" aria-label="Lọc lượt thi">
            <div className={styles.searchField}><Search size={17} aria-hidden="true"/><Input type="search" value={query} aria-label="Tìm theo tên hoặc MSSV" placeholder="Tìm theo tên hoặc MSSV..." onChange={e => setQuery(e.target.value)}/></div>
            <Select aria-label="Lọc cảnh báo" value={filter} onChange={e => { setFilter(e.target.value); setPage(1); }}><option value="all">Tất cả sinh viên</option><option value="with_alerts">Có cảnh báo</option><option value="unresolved">Chưa xử lý</option><option value="confirmed">Đã xác nhận</option><option value="dismissed">Đã bỏ qua</option></Select>
            <Select aria-label="Mức cảnh báo cao nhất" value={severity} onChange={e => { setSeverity(e.target.value); setPage(1); }}><option value="">Tất cả mức độ</option>{Object.entries(severityLabels).map(([key,label]) => <option key={key} value={key}>{label}</option>)}</Select>
            <Button className={styles.refresh} variant="outline" disabled={loading} onClick={refresh}><RefreshCw size={16} aria-hidden="true"/>Làm mới</Button>
          </div>
          <div className={styles.tableWrap}><table className={`ui-table ${styles.table}`}><thead><tr><th>Sinh viên / MSSV</th><th>Lượt thi</th><th>Trạng thái</th><th>Cảnh báo</th><th>Mức cao nhất</th><th>Xác nhận / Bỏ qua</th><th><span className="sr-only">Thao tác</span></th></tr></thead><tbody>{data.attempts.map(item => <tr key={item.id}>
            <td data-label="Sinh viên">
              <div className={styles.identity}>
                <span className={styles.initials} aria-hidden="true">{initials(item.student.full_name)}</span>
                <div><Link className={styles.studentName} href={`${root}/${item.id}${scope}`} aria-label={`Xem các lần làm của ${item.student.full_name}, lần ${item.attempt_number}`}><strong>{item.student.full_name}</strong></Link><small>{item.student.student_code || 'Chưa có MSSV'}</small></div>
              </div>
            </td>
            <td data-label="Lượt thi"><strong>Lần làm thứ {item.attempt_number}</strong></td>
            <td data-label="Trạng thái"><AttemptStatusBadge status={item.status} /></td>
            <td data-label="Cảnh báo"><span className={styles.alertCount}><strong>{item.total}</strong>{item.new > 0 && <span className={`${styles.chip} ${styles.amber}`}>{item.new} chưa xem</span>}</span></td>
            <td data-label="Mức cao nhất"><span className={`${styles.chip} ${styles[item.highest_severity ?? 'neutral']}`}>{item.highest_severity ? severityLabels[item.highest_severity] : 'Không có cảnh báo'}</span></td>
            <td data-label="Xác nhận / Bỏ qua"><span className={styles.reviewCount}><strong>{item.confirmed}</strong> / {item.dismissed}</span></td>
            <td><Link className={`ui-button ui-button-outline ${styles.detailLink}`} href={`${root}/${item.id}${scope}`} aria-label={`Xem chi tiết ${item.student.full_name}, lần ${item.attempt_number}`}>Xem chi tiết<ChevronRight size={15} aria-hidden="true"/></Link></td>
          </tr>)}</tbody></table></div>
          {!data.attempts.length && <p className={styles.noMatches}>Không có lượt thi phù hợp bộ lọc.</p>}
          <nav className={styles.pagination} aria-label="Phân trang lượt thi">
            <span>{data.pagination.total} lượt thi phù hợp · Trang {data.pagination.page}</span>
            <div><Button variant="outline" disabled={loading || page <= 1} onClick={() => setPage(value => value - 1)}>Trang trước</Button><Button variant="outline" disabled={loading || page * data.pagination.limit >= data.pagination.total} onClick={() => setPage(value => value + 1)}>Trang sau</Button></div>
          </nav>
        </section>
      </>}
      <p className={styles.disclaimer}><Info size={17} aria-hidden="true"/>Cảnh báo hỗ trợ giảng viên xem xét. Điểm thi được xử lý riêng.</p>
    </>}
    {attemptId && <StudentEventTimeline suspended={!!event} key={`${examId}:${attemptId}:${simulated}`} examId={examId} attemptId={attemptId} simulated={simulated} revision={revision + realtime.revision} onClose={closeDetail} onEvent={setEvent} onAttempt={student} onReopened={refresh}/>}
    {event && <ProctorEventDetail key={event} id={event} examId={examId} revision={revision + realtime.revision} onClose={closeEvent} onBackToTimeline={attemptId ? closeEvent : undefined} onReviewed={refresh} onStudent={student}/>}
  </div>;
}
