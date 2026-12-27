'use client';

import Link from 'next/link';
import { ArrowLeft, ArrowRight, Clock3, RotateCcw } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { QuestionImages } from '@/components/questions/QuestionImages';
import { Badge, Button, Modal, Textarea } from '@/components/ui';
import { examOptions, examSelection } from '@/lib/exam-answer-options';
import { questionTypeLabel, type SelectionQuestion } from '@/lib/question-selection';
import styles from './preview.module.css';
import { PracticeProctor } from './PracticeProctor';

function checkChoice(question: SelectionQuestion, selected: string[]) {
  if (question.type !== 'mcq_single' && question.type !== 'mcq_multi') return null;
  const expected = examSelection(question.correct_answer_json);
  if (!expected.length) return null;
  return expected.length === selected.length && expected.every(value => selected.includes(value));
}

// Runs only within the existing teacher/admin preview. Nothing is sent to the attempts API.
export function PracticeExam({ title, questions, minutes }: {
  title: string; questions: SelectionQuestion[]; minutes: number;
}) {
  const duration = minutes * 60;
  const [deadline, setDeadline] = useState(() => Date.now() + duration * 1000);
  const [remaining, setRemaining] = useState(duration);
  const [answers, setAnswers] = useState<Record<string, string[]>>({});
  const [index, setIndex] = useState(0);
  const [confirming, setConfirming] = useState(false);
  const [finished, setFinished] = useState(false);

  useEffect(() => {
    if (finished) return;
    function updateClock() {
      const seconds = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
      setRemaining(seconds);
      if (seconds === 0) { setConfirming(false); setFinished(true); }
    }
    updateClock();
    const timer = window.setInterval(updateClock, 1000);
    return () => window.clearInterval(timer);
  }, [deadline, finished]);

  const indexStrip = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const current = indexStrip.current?.querySelector<HTMLElement>('[aria-current="step"]');
    if (current && current.parentElement && current.parentElement.scrollWidth > current.parentElement.clientWidth) {
      const strip = current.parentElement;
      strip.scrollLeft += current.getBoundingClientRect().left - strip.getBoundingClientRect().left - (strip.clientWidth - current.offsetWidth) / 2;
    }
  }, [index]);
  const question = questions[index];
  const options = examOptions(question.options_json);
  const chosen = answers[question.id] ?? [];
  const multi = question.type === 'mcq_multi';
  const answered = (q: SelectionQuestion) => answers[q.id]?.some(value => value.trim());
  const count = questions.filter(answered).length;
  const results = finished ? questions.map(q => checkChoice(q, answers[q.id] ?? [])) : [];
  const graded = results.filter(value => value !== null).length;
  const correct = results.filter(Boolean).length;
  const points = (i: number) => questions[i].points ?? questions[i].default_points;
  const score = (max: boolean) => results.reduce<number>((sum, value, i) =>
    sum + (value !== null && (max || value) ? points(i) : 0), 0).toLocaleString('vi-VN', {maximumFractionDigits: 2});

  function record(values: string[]) {
    if (finished || Date.now() >= deadline) return;
    setAnswers(previous => ({...previous, [question.id]: values}));
  }
  function restart() {
    setIndex(0); setAnswers({}); setRemaining(duration);
    setDeadline(Date.now() + duration * 1000); setFinished(false);
  }
  return <div className={`workspace-page ${styles.page} ${styles.practicePage}`}>
    <div className={styles.backBar}>
      <Link href="/dashboard/monitor" className={styles.back}><ArrowLeft size={17} aria-hidden="true" />Giám sát kỳ thi</Link>
      <span className={styles.readonly}>Không dùng camera hoặc micro · Không lưu kết quả vào hệ thống</span>
    </div>
    <section className={styles.header} aria-labelledby="practice-title">
      <div className={styles.examHeading}>
        <span className={styles.eyebrow}>{finished ? (remaining ? 'Kết quả làm thử' : 'Hết giờ làm thử') : 'Làm thử'}</span>
        <h1 id="practice-title">{title}</h1>
        {finished ? <div role="status">
          {graded > 0 && <strong>Trắc nghiệm đúng {correct}/{graded} câu · {score(false)}/{score(true)} điểm</strong>}
          {graded < questions.length && <p>{questions.length - graded} câu tự luận hoặc thiếu đáp án cần tự đối chiếu.</p>}
        </div> : <p>{questions.length} câu hỏi · {minutes} phút</p>}
      </div>
      <div className={styles.modes}>
        {finished ? <Button onClick={restart}><RotateCcw size={16} aria-hidden="true" />Làm lại</Button> : <>
          <span role="timer" className={styles.clock}><Clock3 size={17} aria-hidden="true" />{Math.floor(remaining / 60)}:{String(remaining % 60).padStart(2, '0')}</span>
          <Button onClick={() => setConfirming(true)}>Nộp bài thử</Button>
        </>}
      </div>
    </section>
    <div className={`${styles.layout} ${process.env.NODE_ENV === 'development' ? styles.withProctor : ''}`}>
      <aside className={styles.indexPanel} aria-label="Danh sách câu hỏi">
        <strong>Đã trả lời {count}/{questions.length} câu</strong>
        <div className={styles.indexGrid} ref={indexStrip}>{questions.map((item, i) =>
          <button key={item.id} type="button" aria-label={`Đi đến câu ${i + 1}${answered(item) ? ', đã trả lời' : ''}`}
            data-answered={!!answered(item)} aria-current={index === i ? 'step' : undefined}
            onClick={() => setIndex(i)}>{i + 1}</button>
        )}</div>
      </aside>
      <section className={styles.questions} aria-label="Làm thử đề thi">
        <article className={styles.questionCard} key={question.id}>
          <div className={styles.questionTop}><Badge>{questionTypeLabel(question.type)}</Badge>
            <span>Câu {index + 1} / {questions.length}</span><span className={styles.points}>{points(index)} điểm</span>
          </div>
          <h2 id="practice-question">{question.content}</h2>
          <QuestionImages images={question.images} />
          {question.type === 'essay' ? <Textarea rows={6} aria-label="Câu trả lời tự luận" value={chosen[0] ?? ''}
            readOnly={finished} onChange={event => record([event.target.value])} /> :
            (multi || question.type === 'mcq_single') && options.length ?
            <div className={styles.options} role="group" aria-labelledby="practice-question">
              {options.map(({value, label}, i) => <label className={styles.practiceOption} key={i}>
                <input type={multi ? 'checkbox' : 'radio'} name={question.id} checked={chosen.includes(value)}
                  disabled={finished} onChange={event => record(!multi ? [value] : event.target.checked
                    ? [...chosen, value] : chosen.filter(item => item !== value))} />
                <span>{label}</span>
              </label>)}
            </div> : <p>Chưa có phương án phù hợp để làm thử câu này.</p>}
          {finished && results[index] !== null && <p className={styles.feedback}>
            <strong>{results[index] ? 'Đúng' : answered(question) ? 'Chưa đúng' : 'Chưa trả lời'}</strong>
            {!results[index] && ' · Đáp án đúng: ' + examSelection(question.correct_answer_json).map(value =>
              options.find(option => option.value === value)?.label ?? value).join(', ')}
          </p>}
        </article>
        <nav className={styles.navigation} aria-label="Điều hướng câu hỏi">
          <Button variant="outline" disabled={!index} onClick={() => setIndex(index - 1)}><ArrowLeft size={16} aria-hidden="true" />Câu trước</Button>
          {index + 1 < questions.length ? <Button variant="outline" onClick={() => setIndex(index + 1)}>Câu tiếp theo<ArrowRight size={16} aria-hidden="true" /></Button>
            : !finished && <Button onClick={() => setConfirming(true)}>Nộp bài thử</Button>}
        </nav>
      </section>
      {process.env.NODE_ENV === 'development' && <PracticeProctor key={deadline} finished={finished} />}
    </div>
    <Modal open={confirming} title="Nộp bài thử?" size="small" onClose={() => setConfirming(false)}>
      <p>Bạn đã trả lời {count}/{questions.length} câu. Chỉ các câu trắc nghiệm có đáp án mới được chấm tự động.</p>
      <div className="modal-actions">
        <Button variant="outline" onClick={() => setConfirming(false)}>Làm tiếp</Button>
        <Button onClick={() => { setConfirming(false); setFinished(true); setIndex(0); }}>Xem kết quả</Button>
      </div>
    </Modal>
  </div>;
}
