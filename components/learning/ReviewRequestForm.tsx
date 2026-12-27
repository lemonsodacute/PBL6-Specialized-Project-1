'use client';
import Link from 'next/link';
import { useState } from 'react';
import { Button } from '@/components/ui';
import { learningApi } from '@/lib/learning';
import { friendlyError } from '@/lib/uiErrors';
import styles from './Learning.module.css';

export function ReviewRequestForm({ kind, attemptId, questionId, eventId, onSent, duringExam = false }: { kind: 'GRADE' | 'PROCTOR'; attemptId: string; questionId?: string; eventId?: string; onSent?: () => void; duringExam?: boolean }) {
  const [open, setOpen] = useState(false), [reason, setReason] = useState(''), [busy, setBusy] = useState(false), [error, setError] = useState(''), [sent, setSent] = useState(false);
  const label = kind === 'GRADE' ? 'Yêu cầu phúc khảo câu này' : 'Báo giám sát sai';
  if (sent) return <p role="status" className={styles.success}>Đã gửi yêu cầu cho giảng viên. {duringExam ? 'Bạn có thể tiếp tục làm bài.' : <Link className={styles.link} href={kind === 'PROCTOR' ? `/student/reviews?tab=proctor&attempt=${attemptId}` : '/student/reviews'}>Theo dõi phản hồi</Link>}</p>;
  if (!open) return <Button variant="outline" onClick={() => setOpen(true)}>{label}</Button>;
  return <form className={styles.form} onSubmit={async event => {
    event.preventDefault(); event.stopPropagation(); setBusy(true); setError('');
    try { await learningApi.request({ kind, attempt_id: attemptId, question_id: questionId, event_id: eventId, reason: reason.trim() }); setSent(true); onSent?.(); }
    catch (cause) { setError(friendlyError(cause, 'Không gửi được yêu cầu.')); }
    finally { setBusy(false); }
  }}>
    <label>{kind === 'GRADE' ? 'Lý do phúc khảo' : 'Nội dung giải trình'}<textarea autoFocus className={styles.textarea} required minLength={10} maxLength={4000} value={reason} onChange={event => setReason(event.target.value)} placeholder="Mô tả cụ thể tình huống và nội dung cần giảng viên xem xét (ít nhất 10 ký tự)." /></label>
    {error && <p role="alert" className={styles.error}>{error}</p>}
    <div className={styles.actions}><Button loading={busy} type="submit" disabled={reason.trim().length < 10}>Gửi yêu cầu</Button><Button variant="ghost" type="button" disabled={busy} onClick={() => setOpen(false)}>Hủy</Button></div>
  </form>;
}
