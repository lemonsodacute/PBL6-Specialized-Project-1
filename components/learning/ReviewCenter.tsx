'use client';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { Button, Card, Input, LoadingSkeleton, PageHeader, Select } from '@/components/ui';
import { StudentPageHeader } from '@/components/student/StudentPageHeader';
import { learningApi, learningDate, reviewLabels, type LearningAlert, type Review } from '@/lib/learning';
import { friendlyError } from '@/lib/uiErrors';
import type { ObjectCorrection } from '@/lib/proctoring';
import { ObjectCorrectionSelect } from '@/components/proctoring/ObjectCorrectionSelect';
import { ReviewRequestForm } from './ReviewRequestForm';
import styles from './Learning.module.css';

function ReviewCard({ review, managed, refresh }: { review: Review; managed: boolean; refresh: () => void }) {
  const [correction, setCorrection] = useState<ObjectCorrection | ''>('');
  const [response, setResponse] = useState(''), [points, setPoints] = useState(String(review.current_points ?? '')), [decision, setDecision] = useState<'ACCEPTED' | 'REJECTED'>('ACCEPTED'), [busy, setBusy] = useState(false), [error, setError] = useState('');
  return <Card className={styles.card}>
    <div className={styles.toolbar}><div className={styles.meta}><strong>{review.exam_title}</strong><span>{learningDate(review.created_at)}</span></div><strong>{reviewLabels[review.status]}</strong></div>
    {managed && <p>{review.student_name} {review.student_code ? `· ${review.student_code}` : ''}</p>}
    <h3>{review.target_label}</h3><p className={styles.meta}>{review.kind === 'GRADE' ? `Điểm hiện tại: ${review.current_points ?? 'Chưa chấm'} / ${review.max_points}` : 'Giải trình cảnh báo giám sát'}</p>
    <div className={styles.quote}><strong>Nội dung yêu cầu</strong><p>{review.reason}</p></div>
    <div className={styles.actions}><Link className={styles.link} href={managed ? review.kind === 'GRADE' ? `/dashboard/exams/${review.exam_id}/grade/${review.attempt_id}` : `/dashboard/monitor/${review.exam_id}/${review.attempt_id}?event=${review.event_id}` : `/student/attempts/${review.attempt_id}/result`}>{managed ? review.kind === 'GRADE' ? 'Xem bài làm và đáp án' : 'Xem cảnh báo và bằng chứng' : 'Xem bài làm'}</Link></div>
    {review.response && <div className={styles.quote}><strong>Phản hồi của {review.reviewer_name || 'giảng viên'}</strong><p>{review.response}</p>{review.kind === 'GRADE' && <p>Điểm khi xử lý: {review.previous_points ?? '—'} → {review.revised_points ?? '—'}</p>}{review.reviewed_at && <small>{learningDate(review.reviewed_at)}</small>}</div>}
    {managed && review.status === 'PENDING' && <form className={styles.form} onSubmit={async event => {
      event.preventDefault(); setBusy(true); setError('');
      try { await learningApi.decision(review, decision, response.trim(), points, decision === 'ACCEPTED' && correction ? correction : undefined); refresh(); }
      catch (cause) { setError(friendlyError(cause, 'Không lưu được kết quả xử lý.')); }
      finally { setBusy(false); }
    }}>
      <div className={styles.toolbar}><label>Kết luận<Select value={decision} onChange={event => setDecision(event.target.value as typeof decision)}><option value="ACCEPTED">Chấp nhận {review.kind === 'GRADE' ? 'phúc khảo' : 'giải trình'}</option><option value="REJECTED">Không chấp nhận</option></Select></label>
        {review.kind === 'GRADE' && decision === 'ACCEPTED' && <label>Điểm sau phúc khảo<Input required type="number" min={0} max={Number(review.max_points)} step="0.01" value={points} onChange={event => setPoints(event.target.value)} /></label>}
      </div>
      {review.object_event_type && decision === 'ACCEPTED' && <ObjectCorrectionSelect eventType={review.object_event_type} value={correction} onChange={setCorrection} disabled={busy} />}
      <label>Phản hồi cho sinh viên<textarea className={styles.textarea} required minLength={5} maxLength={4000} value={response} onChange={event => setResponse(event.target.value)} placeholder="Giải thích kết luận và căn cứ xem xét" /></label>
      {review.kind === 'PROCTOR' && <p className={styles.meta}>Chấp nhận giải trình sẽ hủy lỗi cho sinh viên. Chọn vật thể thực tế nếu cần ghi nhận nhãn sửa cho AI. Nếu cần mở lại bài thi, thực hiện trong màn hình giám sát.</p>}
      {error && <p role="alert" className={styles.error}>{error}</p>}<Button type="submit" loading={busy} disabled={response.trim().length < 5}>Lưu kết luận</Button>
    </form>}
  </Card>;
}

export default function ReviewCenter({ managed = false }: { managed?: boolean }) {
  const params = useSearchParams();
  return <ReviewList key={params.toString()} managed={managed} />;
}

function ReviewList({managed}: {managed:boolean}) {
  const params = useSearchParams(), reviewId = params.get('review'), attemptId = params.get('attempt') || undefined;
  const [tab, setTab] = useState<'GRADE' | 'PROCTOR' | 'ALERTS'>(!managed && params.get('tab') === 'alerts' ? 'ALERTS' : params.get('tab') === 'proctor' ? 'PROCTOR' : 'GRADE');
  const [status, setStatus] = useState(managed && !reviewId ? 'PENDING' : ''), [page, setPage] = useState(1), [total, setTotal] = useState(0), [version, setVersion] = useState(0);
  const [reviews, setReviews] = useState<Review[]>([]), [alerts, setAlerts] = useState<LearningAlert[]>([]), [loading, setLoading] = useState(true), [error, setError] = useState('');
  useEffect(() => {
    let active = true; setLoading(true); setError('');
    const query = new URLSearchParams({ kind: tab === 'ALERTS' ? 'PROCTOR' : tab, page: String(page) });
    if (reviewId) query.set('review_id', reviewId);
    if (status) query.set('status', status); if (attemptId) query.set('attempt_id', attemptId);
    const load = async () => { try {
      if (tab === 'ALERTS') { const result = await learningApi.alerts(page, attemptId); if (active) { setAlerts(result.data); setTotal(result.meta.total); } }
      else { const result = await learningApi.reviews(query); if (active) { setReviews(result.data); setTotal(result.meta.total); } }
    } catch (cause) { if (active) setError(friendlyError(cause, 'Không tải được danh sách yêu cầu.')); } finally { if (active) setLoading(false); } };
    void load(); return () => { active = false; };
  }, [tab, status, page, version, attemptId, reviewId]);
  const refresh = () => setVersion(value => value+1);
  return <div className={`workspace-page ${styles.page}`}>
    {managed ? <PageHeader mode="context" title="Phúc khảo & giải trình" /> : <StudentPageHeader title="Phúc khảo & giải trình" />}
    <p className={styles.intro}>{managed ? 'Xem bài làm hoặc bằng chứng, phản hồi từng yêu cầu và lưu kết luận xử lý.' : 'Theo dõi yêu cầu phúc khảo điểm và gửi giải thích cho các cảnh báo giám sát. Cảnh báo tự động cần được giảng viên xem xét.'}</p>
    {reviewId ? <div className={styles.toolbar}>
      <Link className={styles.link} href={(managed ? '/dashboard/reviews' : '/student/reviews') + '?tab=' + tab.toLowerCase()}>
        ← {tab === 'PROCTOR' ? 'Danh sách giải trình' : 'Danh sách phúc khảo'}
      </Link><Button variant="outline" onClick={refresh}>Tải lại</Button>
    </div> : <div className={`${styles.toolbar} ${managed ? 'managed-review-filters' : ''}`}><div className={styles.tabs} aria-label="Loại yêu cầu">
      {([['GRADE','Phúc khảo điểm'],['PROCTOR',managed ? 'Giải trình sinh viên' : 'Giải trình đã gửi'], ...(!managed ? [['ALERTS','Cảnh báo của tôi']] : [])] as [typeof tab,string][]).map(([value, label]) => <Button variant="outline" key={value} aria-pressed={tab === value} onClick={() => { setTab(value); setPage(1); }}>{label}</Button>)}
    </div>{tab !== 'ALERTS' && <label>Trạng thái<Select value={status} onChange={event => { setStatus(event.target.value); setPage(1); }}><option value="">Tất cả</option>{Object.entries(reviewLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</Select></label>}<Button variant="outline" onClick={refresh}>Tải lại</Button></div>}
    {attemptId && <p className={styles.meta}>Đang xem yêu cầu của một bài làm. <Link className={styles.link} href={managed ? '/dashboard/reviews' : '/student/reviews'}>Xem tất cả</Link></p>}
    {error && <p role="alert" className={styles.error}>{error}</p>}
    {loading ? <LoadingSkeleton rows={4} /> : !error && <>
      {tab === 'ALERTS' ? alerts.map(alert => <Card className={styles.card} key={alert.id}><div className={styles.meta}><strong>{alert.exam_title}</strong>{alert.attempt_number && <span>Lần thi {alert.attempt_number}</span>}<span>{alert.occurrence_count ?? 1} lần ghi nhận</span><span>{learningDate(alert.occurred_at)}</span></div><h3>{({window_blur:'Rời cửa sổ thi',right_click:'Nhấp chuột phải'} as Record<string,string>)[alert.event_type] || alert.message || alert.event_type}</h3><p>{({ NEW:'Chưa xem xét', REVIEWED:'Đã xem xét', DISMISSED:'Đã hủy lỗi', CONFIRMED:'Giảng viên đã xác nhận' } as Record<string,string>)[alert.status] || alert.status}</p>{alert.review_note && <p className={styles.quote}>{alert.review_note}</p>}{alert.request_id ? <p>Đã gửi giải trình. Xem phản hồi trong mục “Giải trình đã gửi”.</p> : alert.status !== 'DISMISSED' && <ReviewRequestForm kind="PROCTOR" attemptId={alert.attempt_id} eventId={alert.id} onSent={refresh} />}</Card>) : reviews.map(review => <ReviewCard key={`${review.id}:${review.status}:${version}`} review={review} managed={managed} refresh={refresh} />)}
      {!total && <Card><div className={styles.empty}><h2>{tab === 'ALERTS' ? 'Chưa có cảnh báo giám sát' : 'Chưa có yêu cầu phù hợp'}</h2>{!managed && tab === 'GRADE' && <p>Mở chi tiết kết quả bài thi, chọn câu hỏi rồi bấm “Yêu cầu phúc khảo câu này”. <Link className={styles.link} href="/student/grades">Xem kết quả bài thi</Link></p>}</div></Card>}
      {total > 20 && <div className={styles.pagination}><Button variant="outline" disabled={page === 1} onClick={() => setPage(value => value-1)}>Trước</Button><span>Trang {page} / {Math.ceil(total/20)}</span><Button variant="outline" disabled={page*20 >= total} onClick={() => setPage(value => value+1)}>Sau</Button></div>}
    </>}
  </div>;
}
