'use client';
import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { BookOpen, RotateCcw } from 'lucide-react';
import { Button, Card, Input, LoadingSkeleton, Select } from '@/components/ui';
import { StudentPageHeader } from '@/components/student/StudentPageHeader';
import { examOptions, examSelection } from '@/lib/exam-answer-options';
import { learningApi, learningDate, type NotebookQuestion, type Practice } from '@/lib/learning';
import { friendlyError } from '@/lib/uiErrors';
import styles from './Learning.module.css';
import { QuestionImages } from '@/components/questions/QuestionImages';

function answerLabel(q: NotebookQuestion, answer: unknown) {
  const options = examOptions(q.options_json);
  return examSelection(answer).map(id => options.find(item => item.value === id)?.label ?? id).join('; ') || 'Chưa trả lời';
}

function NotebookCard({ question }: { question: NotebookQuestion }) {
  const [note, setNote] = useState(question.note), [mastered, setMastered] = useState(question.mastered), [busy, setBusy] = useState(false), [message, setMessage] = useState(''), [error, setError] = useState('');
  return <Card className={styles.card}>
    <div className={styles.meta}><span>{question.topic || 'Chưa phân chủ đề'}</span><span>·</span><Link className={styles.link} href={`/student/attempts/${question.attempt_id}/result`}>{question.exam_title}</Link></div>
    <h2>{question.content}</h2><QuestionImages images={question.images} attemptId={question.attempt_id} /><p><strong>Bạn đã chọn:</strong> {answerLabel(question, question.student_answer)}</p>
    <details><summary>Xem đáp án và giải thích</summary><div className={styles.section}><p><strong>Đáp án:</strong> {answerLabel(question, question.correct_answer)}</p><p className={styles.answer}>{question.explanation || 'Giảng viên chưa bổ sung lời giải.'}</p></div></details>
    <form className={styles.form} onSubmit={async event => { event.preventDefault(); setBusy(true); setError(''); setMessage(''); try { await learningApi.note(question, note, mastered); setMessage('Đã lưu ghi chú.'); } catch (cause) { setError(friendlyError(cause, 'Không lưu được ghi chú.')); } finally { setBusy(false); } }}>
      <label>Ghi chú của bạn<textarea className={styles.textarea} maxLength={2000} value={note} onChange={event => setNote(event.target.value)} placeholder="Điểm cần nhớ để tránh mắc lại lỗi này…" /></label>
      <label className={styles.check}><input type="checkbox" checked={mastered} onChange={event => setMastered(event.target.checked)} />Đã nắm vững — bỏ qua khi tạo lượt luyện tập mới</label>
      <div className={styles.actions}><Button type="submit" variant="outline" loading={busy}>Lưu ghi chú</Button>{message && <span role="status" className={styles.success}>{message}</span>}</div>{error && <p role="alert" className={styles.error}>{error}</p>}
    </form>
  </Card>;
}

export default function Notebook() {
  const [questions, setQuestions] = useState<NotebookQuestion[]>([]), [topics, setTopics] = useState<string[]>([]), [topic, setTopic] = useState(''), [page, setPage] = useState(1), [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true), [busy, setBusy] = useState(false), [error, setError] = useState(''), [count, setCount] = useState(10), [version, setVersion] = useState(0);
  const [practice, setPractice] = useState<Practice | null>(null), [answers, setAnswers] = useState<Record<string, string[]>>({}), [history, setHistory] = useState<Omit<Practice, 'questions' | 'responses'>[]>([]);
  useEffect(() => { let active = true; setLoading(true); setError(''); void Promise.all([learningApi.notebook(page, topic), learningApi.history()]).then(([list, past]) => { if (active) { setQuestions(list.data); setTotal(list.meta.total); setTopics(list.meta.topics || []); setHistory(past.data); } }).catch(cause => { if (active) setError(friendlyError(cause, 'Không tải được sổ tay.')); }).finally(() => { if (active) setLoading(false); }); return () => { active = false; }; }, [page, topic, version]);
  const run = useCallback(async (action: () => Promise<{ data: Practice }>) => {
    setBusy(true); setError('');
    try { const result = await action(); setPractice(result.data); setAnswers({}); }
    catch (cause) { setError(friendlyError(cause, 'Không mở được lượt luyện tập.')); }
    finally { setBusy(false); }
  }, []);
  return <div className={`workspace-page ${styles.page}`}>
    <StudentPageHeader title="Sổ tay câu sai" /><p className={styles.intro}>Ôn lại câu trắc nghiệm làm sai hoặc bỏ trống từ những bài đã nộp và được phép công bố đáp án. Kết quả luyện tập được lưu riêng, không thay đổi điểm thi.</p>
    {error && <Card><p role="alert" className={styles.error}>{error}</p><Button variant="outline" onClick={() => setVersion(value => value+1)}>Tải lại</Button></Card>}
    {practice ? <>
      <div className={styles.toolbar}><h2>{practice.submitted_at ? `Kết quả: ${practice.correct_count} / ${practice.total} câu đúng` : `Luyện tập ${practice.total} câu`}</h2><Button variant="outline" disabled={busy} onClick={() => { setPractice(null); setVersion(value => value+1); }}>Về sổ tay</Button></div>
      {!practice.submitted_at && <p className={styles.meta}>Chọn đáp án rồi nộp để xem kết quả. Câu bỏ trống được tính là chưa đúng.</p>}
      <form className={styles.stack} onSubmit={async event => { event.preventDefault(); setBusy(true); setError(''); try { const result = await learningApi.submit(practice.id, answers); setPractice(result.data); } catch (cause) { setError(friendlyError(cause, 'Không nộp được lượt luyện tập.')); } finally { setBusy(false); } }}>
        {practice.questions.map((q, index) => { const result = practice.responses?.find(item => item.question_id === q.question_id); return <Card className={styles.card} key={q.question_id}>
          <h3>{index+1}. {q.content}</h3><QuestionImages images={q.images} attemptId={q.attempt_id} /><fieldset className={styles.options} disabled={!!practice.submitted_at || busy}><legend className={styles.meta}>{q.type === 'mcq_multi' ? 'Chọn các đáp án đúng' : 'Chọn một đáp án đúng'}</legend>
            {examOptions(q.options_json).map(option => <label className={styles.option} key={option.value}><input type={q.type === 'mcq_multi' ? 'checkbox' : 'radio'} name={`practice-${q.question_id}`} checked={(result?.selected || answers[q.question_id] || []).includes(option.value)} onChange={event => setAnswers(previous => ({ ...previous, [q.question_id]: q.type === 'mcq_single' ? [option.value] : event.target.checked ? [...(previous[q.question_id] || []), option.value] : (previous[q.question_id] || []).filter(value => value !== option.value) }))} /><span>{option.label}</span></label>)}
          </fieldset>{result && <div className={styles.section}><strong className={result.is_correct ? styles.success : styles.error}>{result.is_correct ? 'Chính xác' : 'Cần ôn lại'}</strong><p>Đáp án: {answerLabel(q, q.correct_answer)}</p><p className={styles.answer}>{q.explanation}</p></div>}
        </Card>; })}
        {!practice.submitted_at && <Button type="submit" loading={busy}>Nộp lượt luyện tập</Button>}
      </form>
    </> : <>
      <Card className={styles.card}><div className={styles.toolbar}><label>Chủ đề<Select value={topic} onChange={event => { setTopic(event.target.value); setPage(1); }}><option value="">Tất cả chủ đề</option>{topics.map(item => <option key={item}>{item}</option>)}</Select></label><label>Số câu luyện tập<Input type="number" min={1} max={30} value={count} onChange={event => setCount(Number(event.target.value))} /></label><Button loading={busy} disabled={loading || !total || count < 1 || count > 30} onClick={() => void run(() => learningApi.start(topic, count))}><RotateCcw size={17} aria-hidden="true" />Tạo lượt luyện tập</Button></div></Card>
      {loading ? <LoadingSkeleton rows={4} /> : questions.length ? <><p className={styles.meta}>{total} câu cần xem lại</p>{questions.map(q => <NotebookCard key={`${q.question_id}:${q.attempt_id}`} question={q} />)}<div className={styles.pagination}><Button variant="outline" disabled={page === 1} onClick={() => setPage(value => value-1)}>Trước</Button><span>Trang {page} / {Math.max(1, Math.ceil(total/20))}</span><Button variant="outline" disabled={page*20 >= total} onClick={() => setPage(value => value+1)}>Sau</Button></div></> : !error && <Card><div className={styles.empty}><BookOpen size={30} aria-hidden="true" /><h2>Chưa có câu sai để ôn tập</h2><p>Câu hỏi sẽ xuất hiện khi bài thi được công bố đáp án và cho phép xem lại.</p></div></Card>}
      {!!history.length && <Card className={styles.card}><h2>Lượt luyện tập gần đây</h2>{history.map(item => <div key={item.id} className={styles.history}><span>{learningDate(item.created_at)} · {item.submitted_at ? `${item.correct_count}/${item.total} câu đúng` : `${item.total} câu · Chưa nộp`}</span><Button variant="outline" disabled={busy} onClick={() => void run(() => learningApi.practice(item.id))}>{item.submitted_at ? 'Xem lại' : 'Tiếp tục'}</Button></div>)}</Card>}
    </>}
  </div>;
}
