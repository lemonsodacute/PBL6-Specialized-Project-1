'use client';
import { useCallback, useEffect, useState } from 'react';
import { Button, Card, Input, Select } from '@/components/ui';
import { apiFetch } from '@/lib/api';
import { friendlyError } from '@/lib/uiErrors';
import { recordingDuration } from '@/lib/class-recordings';
import styles from './Learning.module.css';

type Chapter = { seconds: number; title: string; summary: string; source_excerpt: string };
type RevisionQuestion = { question: string; answer: string; source_excerpt: string };
type Content = { overview: string; chapters: Chapter[]; questions: RevisionQuestion[] };
type Summary = { status: 'PROCESSING' | 'DRAFT' | 'PUBLISHED' | 'FAILED'; version: number; content: Content | null; transcript?: string; source?: string; error_message?: string; published_at: string | null };
type Detail = { summary: Summary | null; can_manage: boolean; can_generate: boolean; audio_available: boolean; can_retry: boolean };

export default function LessonSummary({ recordingId, onSeek }: { recordingId: string; onSeek: (seconds: number) => void }) {
  const [detail, setDetail] = useState<Detail | null>(null), [error, setError] = useState(''), [busy, setBusy] = useState(false), [notice, setNotice] = useState('');
  const [source, setSource] = useState<'recording' | 'transcript'>('recording'), [transcript, setTranscript] = useState(''), [editing, setEditing] = useState<Content | null>(null), [editVersion, setEditVersion] = useState(0);
  const path = `/recordings/${recordingId}/summary`;
  const reload = useCallback(async () => { const result = await apiFetch<{ data: Detail }>(path); setDetail(result.data); return result.data; }, [path]);
  useEffect(() => {
    let active = true;
    const check = async () => { try { const result = await apiFetch<{ data: Detail }>(path); if (active) { setDetail(result.data); setError(''); } } catch (cause) { if (active) { setDetail(null); setError(friendlyError(cause, 'Không tải được tóm tắt.')); } } };
    void check(); const timer = window.setInterval(() => void check(), 5000);
    return () => { active = false; window.clearInterval(timer); };
  }, [path]);
  const action = async (work: () => Promise<unknown>, message: string) => {
    setBusy(true); setError(''); setNotice('');
    try { await work(); await reload(); setNotice(message); }
    catch (cause) { setError(friendlyError(cause, 'Không cập nhật được tóm tắt.')); }
    finally { setBusy(false); }
  };
  const summary = detail?.summary, content = summary?.content, processing = summary?.status === 'PROCESSING';
  return <Card className={`${styles.page} ${styles.card}`}>
    <div className={styles.toolbar}><h2>Tóm tắt & ôn tập buổi học</h2>{summary && <span className={styles.meta}>{({ PROCESSING: 'Đang tạo tóm tắt…', DRAFT: 'Bản nháp chờ duyệt', PUBLISHED: 'Đã chia sẻ với sinh viên', FAILED: 'Chưa tạo được tóm tắt' })[summary.status]}</span>}</div>
    {error && <p role="alert" className={styles.error}>{error}</p>}{notice && <p role="status" className={styles.success}>{notice}</p>}
    {!detail && !error && <p role="status">Đang tải tóm tắt…</p>}
    {detail && !detail.can_manage && !summary && <p className={styles.intro}>Giảng viên chưa công bố tóm tắt cho bản ghi này.</p>}
    {detail?.can_manage && <>
      <p className={styles.intro}>AI tạo bản nháp từ lời nói trong buổi học. Kiểm tra nội dung, mốc thời gian và câu hỏi ôn tập trước khi chia sẻ với sinh viên.</p>
      {summary?.error_message && <p role="alert" className={styles.error}>{summary.error_message}</p>}
      {processing && <p role="status">Đang xử lý. Bạn có thể rời trang và quay lại để xem kết quả.{detail.can_retry ? ' Lần xử lý trước đã quá hạn; bạn có thể thử lại.' : ''}</p>}
      {(!processing || detail.can_retry) && !editing && <details open={!content}><summary>{content ? 'Tạo lại bản tóm tắt' : 'Tạo bản tóm tắt'}</summary><form className={styles.form} onSubmit={event => {
        event.preventDefault(); void action(() => apiFetch(path+'/generate', { method: 'POST', body: { source, transcript: source === 'transcript' ? transcript.trim() : null, expected_version: summary?.version || 0 } }), 'Đã bắt đầu tạo bản nháp.');
      }}>
        <label>Nguồn nội dung<Select value={source} onChange={event => setSource(event.target.value as typeof source)}><option value="recording">Âm thanh từ bản ghi</option><option value="transcript">Nhập bản chép lời</option></Select></label>
        {source === 'recording' && !detail.audio_available && <p className={styles.meta}>Máy chủ chưa có bộ xử lý âm thanh FFmpeg. Bạn có thể chọn “Nhập bản chép lời” để tạo tóm tắt.</p>}
        {source === 'transcript' && <label>Bản chép lời<textarea className={styles.textarea} rows={8} required minLength={30} maxLength={200000} value={transcript} onChange={event => setTranscript(event.target.value)} placeholder="Dán bản chép lời thực tế. Nếu có mốc thời gian, dùng dạng [120s] nội dung…" /></label>}
        {!detail.can_generate && <p className={styles.error}>Dịch vụ AI chưa được cấu hình trên máy chủ.</p>}
        {content && <p className={styles.meta}>Tạo lại sẽ thay nội dung hiện tại bằng bản nháp mới và cần duyệt lại trước khi chia sẻ.</p>}
        <Button type="submit" loading={busy} disabled={!detail.can_generate || source === 'recording' && !detail.audio_available || source === 'transcript' && transcript.trim().length < 30}>{content ? 'Tạo lại bản nháp' : 'Tạo tóm tắt'}</Button>
      </form></details>}
      {summary?.transcript && <details><summary>Xem bản chép lời nguồn</summary><div className={styles.transcript}>{summary.transcript}</div><Button variant="outline" onClick={() => { setTranscript(summary.transcript || ''); setSource('transcript'); }}>Dùng bản chép lời này để tạo lại</Button></details>}
    </>}
    {content && !editing && <>
      <p className={styles.answer}>{content.overview}</p>
      <section className={styles.section}><h3>Các phần chính</h3>{content.chapters.map((chapter, index) => <article className={styles.chapter} key={index}><Button variant="outline" onClick={() => onSeek(chapter.seconds)} aria-label={`Phát từ ${recordingDuration(chapter.seconds)}: ${chapter.title}`}>{recordingDuration(chapter.seconds)}</Button><div className={styles.stack}><h3>{chapter.title}</h3><p className={styles.answer}>{chapter.summary}</p><details><summary>Trích dẫn nguồn</summary><p className={styles.quote}>{chapter.source_excerpt}</p></details></div></article>)}</section>
      {!!content.questions.length && <section className={styles.section}><h3>Câu hỏi ôn tập</h3>{content.questions.map((question, index) => <div className={styles.editor} key={index}><h3>{index+1}. {question.question}</h3><details><summary>Xem gợi ý trả lời</summary><p className={styles.answer}>{question.answer}</p><blockquote className={styles.quote}>{question.source_excerpt}</blockquote></details></div>)}</section>}
      {detail?.can_manage && <div className={styles.actions}><Button variant="outline" disabled={busy} onClick={() => { setEditing(structuredClone(content)); setEditVersion(summary!.version); }}>Chỉnh sửa bản nháp</Button><Button loading={busy} onClick={() => void action(() => apiFetch(path+'/publication', { method: 'POST', body: { expected_version: summary!.version, publish: summary!.status !== 'PUBLISHED' } }), summary!.status === 'PUBLISHED' ? 'Đã ẩn tóm tắt khỏi sinh viên.' : 'Đã duyệt và chia sẻ tóm tắt.')}>{summary!.status === 'PUBLISHED' ? 'Ẩn tóm tắt' : 'Duyệt & chia sẻ với sinh viên'}</Button></div>}
    </>}
    {editing && detail?.can_manage && <form className={styles.form} onSubmit={event => { event.preventDefault(); void action(async () => { await apiFetch(path, { method: 'PUT', body: { expected_version: editVersion, content: editing } }); setEditing(null); }, 'Đã lưu bản nháp. Hãy duyệt để chia sẻ với sinh viên.'); }}>
      <label>Tổng quan<textarea className={styles.textarea} required minLength={10} maxLength={6000} value={editing.overview} onChange={event => setEditing({ ...editing, overview: event.target.value })} /></label>
      {editing.chapters.map((chapter, index) => <fieldset className={styles.editor} key={index}><legend>Phần {index+1}</legend>
        <label>Mốc thời gian (giây)<Input type="number" required min={0} value={chapter.seconds} onChange={event => setEditing({ ...editing, chapters: editing.chapters.map((item, i) => i === index ? { ...item, seconds: Number(event.target.value) } : item) })} /></label>
        {(['title','summary','source_excerpt'] as const).map(field => <label key={field}>{({ title:'Tiêu đề', summary:'Nội dung', source_excerpt:'Trích dẫn nguyên văn từ bản chép lời' })[field]}<textarea className={styles.textarea} required maxLength={field === 'title' ? 180 : field === 'summary' ? 2500 : 600} value={chapter[field]} onChange={event => setEditing({ ...editing, chapters: editing.chapters.map((item, i) => i === index ? { ...item, [field]: event.target.value } : item) })} /></label>)}
        <Button variant="ghost" type="button" disabled={editing.chapters.length === 1} onClick={() => setEditing({ ...editing, chapters: editing.chapters.filter((_, i) => i !== index) })}>Bỏ phần này</Button>
      </fieldset>)}
      {editing.questions.map((question, index) => <fieldset className={styles.editor} key={index}><legend>Câu ôn tập {index+1}</legend>{(['question','answer','source_excerpt'] as const).map(field => <label key={field}>{({ question:'Câu hỏi', answer:'Gợi ý trả lời', source_excerpt:'Trích dẫn nguyên văn từ bản chép lời' })[field]}<textarea required className={styles.textarea} maxLength={field === 'question' ? 1000 : field === 'answer' ? 2000 : 600} value={question[field]} onChange={event => setEditing({ ...editing, questions: editing.questions.map((item, i) => i === index ? { ...item, [field]: event.target.value } : item) })} /></label>)}<Button variant="ghost" type="button" onClick={() => setEditing({ ...editing, questions: editing.questions.filter((_, i) => i !== index) })}>Bỏ câu này</Button></fieldset>)}
      <div className={styles.actions}><Button type="submit" loading={busy}>Lưu bản nháp</Button><Button variant="outline" type="button" disabled={busy} onClick={() => setEditing(null)}>Hủy chỉnh sửa</Button></div>
    </form>}
  </Card>;
}
