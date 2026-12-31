'use client';

import { Settings, Check, ArrowLeft, ArrowRight } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { Badge, Button, Card, LoadingSkeleton, Modal, Textarea } from '@/components/ui';
import { api, ApiError } from '@/lib/api';
import { QuestionImages } from '@/components/questions/QuestionImages';
import { friendlyError } from '@/lib/uiErrors';
import { verifyCameraEntry } from '@/components/proctoring/verifyCameraEntry';
import { identityError } from '@/lib/identity';
import { isCompletedAttempt } from '@/lib/studentExamStatus';
import {isSupportedQuestionType} from '@/lib/question-selection';
import type { AttemptStatus, JsonValue, Question, SeverityLevel, ViolationType } from '@/types';
import { StudentCallResponder } from '@/components/proctoring/StudentCallResponder';
import { useExamMedia } from '@/components/proctoring/useExamMedia';
import { useProctorInput, type ScreeningMode } from '@/components/proctoring/useProctorInput';
import { forgetExamDeviceSetup, hasExamDeviceSetup } from '@/components/proctoring/examMediaTransfer';
import { GazeCalibrationPanel } from '@/components/proctoring/GazeCalibrationPanel';
import type { GazeCalibrationSample, GazeCalibrationProgress } from '@/components/proctoring/useProctorInput';
import { GazeCalibrationStatus } from '@/components/proctoring/GazeCalibrationStatus';
import { ExamDeviceSetup } from '@/components/proctoring/ExamDeviceSetup';
import type { PreviewSink } from '@/components/proctoring/CameraOverlay';
import { FloatingCamera } from '@/components/proctoring/FloatingCamera';
import { examEssay, examOptions, examSelection } from '@/lib/exam-answer-options';
import { StudentWarnings, useStudentWarnings } from '@/components/proctoring/StudentWarnings';

const formatTime = (seconds: number) => `${String(Math.floor(Math.max(seconds, 0) / 60)).padStart(2, '0')}:${String(Math.max(seconds, 0) % 60).padStart(2, '0')}`;
const severity: Record<ViolationType, SeverityLevel> = { tab_switch: 'medium', window_blur: 'medium', copy: 'high', paste: 'high', fullscreen_exit: 'high', right_click: 'low', devtools_open: 'high', network_offline: 'medium', network_online: 'low', multi_monitor: 'critical', other: 'low' };
const terminal = (status?: string) => Boolean(status && isCompletedAttempt(status));
const unwrap = <T,>(response: unknown): T => ((response as { data?: T }).data ?? response) as T;
function exitFullscreen() {
  const doc = document as Document & { webkitFullscreenElement?: Element; webkitExitFullscreen?: () => Promise<void> };
  if (!doc.fullscreenElement && !doc.webkitFullscreenElement) return;
  // Browser teardown is best effort and must never gate result navigation.
  try { void Promise.resolve((doc.exitFullscreen ?? doc.webkitExitFullscreen)?.call(doc)).catch(() => undefined); } catch { /* Already exiting/unsupported. */ }
}

function QuestionAnswer({ question, attemptId, value, disabled, onChange }: { question: Question; attemptId: string; value: JsonValue | undefined; disabled: boolean; onChange: (value: JsonValue) => void }) {
  const options = examOptions(question.options_json);
  if (question.type === 'essay') return <div className="answer-panel"><p className="question-topic">{question.topic} · {question.default_points} điểm</p><h2>{question.content}</h2><QuestionImages images={question.images} attemptId={attemptId} /><Textarea disabled={disabled} value={examEssay(value)} onChange={(event) => onChange(event.target.value)} rows={10} placeholder="Nhập câu trả lời của bạn" /><div className="character-count">{examEssay(value).length} ký tự</div></div>;
  const selected = examSelection(value);
  return <div className="answer-panel"><p className="question-topic">{question.topic} · {question.default_points} điểm</p><h2>{question.content}</h2><QuestionImages images={question.images} attemptId={attemptId} /><div className="answer-options">{options.map((option) => <label className={`answer-option ${selected.includes(option.value) ? 'selected' : ''}`} key={option.value}><input disabled={disabled} type={question.type === 'mcq_single' ? 'radio' : 'checkbox'} checked={selected.includes(option.value)} onChange={() => onChange(question.type === 'mcq_single' ? option.value : selected.includes(option.value) ? selected.filter((item) => item !== option.value) : [...selected, option.value])} /><span className="option-marker" /><span>{option.label}</span></label>)}</div></div>;
}

function isAnswered(value: JsonValue | undefined) { return Array.isArray(value) ? value.length > 0 : String(value ?? '').trim().length > 0; }
function typeLabel(type: Question['type'] | undefined) { return type === 'mcq_single' ? 'MCQ · Một đáp án' : type === 'mcq_multi' ? 'MCQ · Nhiều đáp án' : type === 'essay' ? 'Tự luận' : 'Hình thức đã ngừng hỗ trợ'; }
type RealAttempt = { id: string; exam_id: string; status: AttemptStatus; started_at: string; server_deadline_at: string; submitted_at: string | null; score: number | null; max_score: number | null; remaining_seconds: number; questions: Question[]; answers: { id: string; question_id: string; answer_content: JsonValue | null; saved_at: string }[] };
type ExamSettings = { title: string; duration_minutes: number; require_camera: boolean; require_mic: boolean; require_fullscreen: boolean };

function useAttemptRecorder(attemptId: string | undefined, enabled: boolean, stream: MediaStream | null) {
  const current = useRef<MediaRecorder | null>(null);
  const stop = useCallback(() => { const recorder = current.current; current.current = null; if (recorder && recorder.state !== 'inactive') { try { recorder.stop(); } catch { /* Stream already stopped. */ } } }, []);
  useEffect(() => {
    if (!attemptId || !enabled || !stream || typeof MediaRecorder === 'undefined') return;
    let recorder: MediaRecorder;
    try { recorder = new MediaRecorder(stream, { mimeType: 'video/webm' }); }
    catch { try { recorder = new MediaRecorder(stream); } catch { return; } }
    const chunks: Blob[] = [];
    let uploaded = false;
    current.current = recorder;
    recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
    recorder.onstop = () => { if (!uploaded && chunks.length) { uploaded = true; void api.attempts.uploadRecording(attemptId, new Blob(chunks, { type: recorder.mimeType || 'video/webm' })).catch(() => undefined); } };
    try { recorder.start(1000); } catch { current.current = null; }
    return () => { if (current.current === recorder) stop(); else if (recorder.state !== 'inactive') { try { recorder.stop(); } catch { /* Already stopped. */ } } };
  }, [attemptId, enabled, stream, stop]);
  return stop;
}

function RealStudentAttemptPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [attempt, setAttempt] = useState<RealAttempt | null>(null);
  const [exam, setExam] = useState<ExamSettings | null>(null);
  const [answers, setAnswers] = useState<Record<string, JsonValue>>({});
  const [currentIndex, setCurrentIndex] = useState(0);
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [finished, setFinished] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [submitError, setSubmitError] = useState('');
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [entryState, setEntryState] = useState<{ attemptId: string; phase: 'pending' | 'required' | 'complete' }>({ attemptId: id, phase: 'pending' });
  const gateOpen = entryState.attemptId === id && entryState.phase === 'required';
  const entryComplete = entryState.attemptId === id && entryState.phase === 'complete';
  const [entryBusy, setEntryBusy] = useState(false);
  const [entryNeutral, setEntryNeutral] = useState<GazeCalibrationProgress | null>(null);
  const [entryError, setEntryError] = useState('');
  const entryWorking = useRef(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [fullscreenBlocked, setFullscreenBlocked] = useState(false);
  const [fullscreenError, setFullscreenError] = useState('');
  const cameraPreview: PreviewSink = useRef(null);
  const [screeningMode, setScreeningMode] = useState<ScreeningMode>(null);
  const [gazeCalibrationEnabled, setGazeCalibrationEnabled] = useState(false);
  const [gazeCalibrationSample, setGazeCalibrationSample] = useState<GazeCalibrationSample | null>(null);
  const [gazeCalibrationProgress, setGazeCalibrationProgress] = useState<GazeCalibrationProgress | null>(null);
  const calibrationSampleRenderAt = useRef(0);
  const mounted = useRef(true);
  const submitInFlight = useRef(false); const checkingDeadline = useRef(false);
  const submittedRef = useRef(false);
  // Only a successful browser fullscreen entry counts. Prompting for entry is not an exit.
  const fullscreenHasEntered = useRef(false);
  const pendingSaves = useRef(new Map<string, Promise<void>>());
  const unsaved = useRef(new Map<string, { value: JsonValue }>());
  const [saveWarning, setSaveWarning] = useState('');
  const resources = useRef(new Set<() => void>());
  const initializedAttempt = useRef<string | null>(null);
  const fullscreenCleanup = useRef<ReturnType<typeof setTimeout> | null>(null);
  const requireVideo = Boolean(exam?.require_camera), requireAudio = Boolean(exam?.require_mic);
  const media = useExamMedia(requireVideo, requireAudio, id);
  const entryMediaConfirmed = media.entryConfirmed;
  const stopEntryMedia = media.stopStream;
  const confirmDeviceEntry = media.confirmEntry, hasRequiredTracks = media.hasRequiredTracks, restoreMedia = media.restore, captureFrame = media.captureFrame;
  // A screened exam uploads short verification sequences only. Do not buffer
  // the whole exam in memory, even if the local model is still loading.
  const recordWholeAttempt = !requireVideo || screeningMode === 'legacy';
  const stopRecording = useAttemptRecorder(attempt?.id, attempt?.status === 'in_progress' && !finished && entryComplete && media.ready && recordWholeAttempt, media.stream);
  const monitorVideoRef = useRef<HTMLVideoElement | null>(null);
  const attachMonitor = useCallback((element: HTMLVideoElement | null) => { monitorVideoRef.current = element; media.attachVideo(element); }, [media.attachVideo]);
  const receiveCalibrationSample = useCallback((sample: GazeCalibrationSample) => {
    const now = Date.now();
    if (now - calibrationSampleRenderAt.current < 200) return;
    calibrationSampleRenderAt.current = now;
    setGazeCalibrationSample(sample);
  }, []);
  const setCalibrationMode = useCallback((enabled: boolean) => setGazeCalibrationEnabled(enabled), []);

  const finishAttempt = useCallback((status: AttemptStatus = 'submitted') => {
    if (!mounted.current || submittedRef.current) return;
    submittedRef.current = true;
    unsaved.current.clear();
    setFinished(true); setSubmitting(true); setSettingsOpen(false); setConfirmOpen(false); setFullscreenBlocked(false); setFullscreenError('');
    forgetExamDeviceSetup(id);
    setAttempt(current => current ? { ...current, status } : current);
    resources.current.forEach(cleanup => cleanup()); resources.current.clear();
    stopRecording(); media.stopStream();
    router.replace(`/student/attempts/${id}/result`);
    exitFullscreen();
  }, [id, media.stopStream, router, stopRecording]);

  const onProctorLocked = useCallback(() => finishAttempt('terminated'), [finishAttempt]);
  const studentWarnings = useStudentWarnings(id, attempt?.status === 'in_progress' && !finished && entryComplete, onProctorLocked);
  const { recordBrowser, delivery: warningDelivery } = studentWarnings;
  useProctorInput(attempt?.id, attempt?.status === 'in_progress' && !finished && entryComplete && media.ready && requireVideo, monitorVideoRef, setCalibrationMode, receiveCalibrationSample, setGazeCalibrationProgress, onProctorLocked, cameraPreview, setScreeningMode, studentWarnings.refreshWarnings, studentWarnings.remindLocally);

  useEffect(() => {
    if (fullscreenCleanup.current !== null) clearTimeout(fullscreenCleanup.current);
    mounted.current = true;
    return () => {
      mounted.current = false; resources.current.forEach(cleanup => cleanup()); resources.current.clear();
      // Media/recorder hooks own cleanup. StrictMode replay must not stop their live handoff.
      fullscreenCleanup.current = setTimeout(exitFullscreen, 0);
    };
  }, []);

  useEffect(() => {
    if (initializedAttempt.current === id) return;
    let active = true;
    setLoading(true);
    void api.attempts.get(id).then(async response => {
      if (!active || submittedRef.current) return;
      const raw = unwrap<RealAttempt>(response);
      if (terminal(raw.status)) { finishAttempt(raw.status); return; }
      if (raw.status !== 'in_progress') { router.replace('/student/exams'); return; }
      if (raw.questions?.some(question=>!isSupportedQuestionType(question.type))) throw new ApiError('Unsupported exam format',422,'ORAL_EXAMS_DISABLED');
      const settings = unwrap<ExamSettings>(await api.exams.get(raw.exam_id));
      if (!active || submittedRef.current) return;
      const questions = (raw.questions ?? []).map(question => {
        const options = question.options_json as unknown;
        return { ...question, default_points: Number(question.default_points ?? 0), options_json: options && typeof options === 'object' && 'options' in options ? (options as { options: unknown[] }).options : options } as Question;
      });
      setAttempt({ ...raw, questions }); setExam({ ...settings, require_mic: Boolean(settings.require_mic) });
      initializedAttempt.current = id;
      setSecondsLeft(Math.max(0, Math.min(raw.remaining_seconds, Math.ceil((new Date(raw.server_deadline_at).getTime() - Date.now()) / 1000))));
      setAnswers(Object.fromEntries((raw.answers ?? []).map(answer => [answer.question_id, answer.answer_content])));
      const transferred = entryMediaConfirmed.current && hasRequiredTracks(settings.require_camera, Boolean(settings.require_mic));
      const completed = hasExamDeviceSetup(id, { camera: settings.require_camera, microphone: Boolean(settings.require_mic) });
      if (transferred) confirmDeviceEntry(settings.require_camera, Boolean(settings.require_mic));
      const entryReady = !(settings.require_camera || settings.require_mic) || transferred;
      setEntryState({ attemptId: id, phase: entryReady ? 'complete' : completed ? 'pending' : 'required' });
      // Device setup comes first. Never overlay its dialog with the fullscreen prompt.
      if (settings.require_fullscreen && entryReady) {
        const doc = document as Document & { webkitFullscreenElement?: Element };
        const isFull = Boolean(doc.fullscreenElement || doc.webkitFullscreenElement);
        if (isFull) fullscreenHasEntered.current = true;
        setFullscreenBlocked(!isFull);
      } else {
        setFullscreenBlocked(false);
      }
    }).catch(cause => {
      if (!active) return;
      stopEntryMedia();
      if (cause instanceof ApiError && cause.code === 'SEB_REQUIRED') {
        const examId = (cause.details as {error?: {details?: {exam_id?: string}}} | null)?.error?.details?.exam_id;
        router.replace(examId ? `/student/exams/${encodeURIComponent(examId)}/verify` : '/student/exams');
        return;
      }
      setError(friendlyError(cause, 'Không tải được bài làm.'));
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [id, router, finishAttempt, entryMediaConfirmed, stopEntryMedia, confirmDeviceEntry, hasRequiredTracks]);

  useEffect(() => {
    if (!attempt || !exam || entryState.attemptId !== id || entryState.phase !== 'pending') return;
    let active = true;
    void (async () => {
      try {
        if (!await restoreMedia()) { if (active) setEntryState({ attemptId: id, phase: 'required' }); return; }
        if (!active || submittedRef.current) return;
        if (exam.require_camera) {
          const proofId = await verifyCameraEntry(attempt.exam_id, true, captureFrame, setEntryNeutral,
            () => active && !submittedRef.current, media.withGlasses);
          if (!proofId || !active || submittedRef.current) return;
          if (!hasRequiredTracks(true, Boolean(exam.require_mic))) throw new Error('Thiết bị đã ngắt kết nối. Vui lòng kiểm tra lại.');
          const resumed = unwrap<{ id: string }>(await api.attempts.start(attempt.exam_id, proofId, attempt.id));
          if (resumed.id !== attempt.id) throw new Error('Lượt thi đã thay đổi. Vui lòng tải lại trang.');
        }
        if (!active || submittedRef.current) return;
        if (!confirmDeviceEntry()) throw new Error('Thiết bị chưa sẵn sàng. Vui lòng kiểm tra lại.');
        setEntryState({ attemptId: id, phase: 'complete' });
        if (exam.require_fullscreen) {
          const doc = document as Document & { webkitFullscreenElement?: Element };
          const isFull = Boolean(doc.fullscreenElement || doc.webkitFullscreenElement);
          if (isFull) fullscreenHasEntered.current = true;
          setFullscreenBlocked(!isFull);
        }
      } catch (cause) {
        if (active && !submittedRef.current) {
          setEntryError(identityError(cause));
          setEntryState({ attemptId: id, phase: 'required' });
        }
      }
    })();
    return () => { active = false; };
  }, [id, attempt?.id, exam?.require_camera, exam?.require_mic, exam?.require_fullscreen, entryState.attemptId, entryState.phase, restoreMedia, media.withGlasses, captureFrame, confirmDeviceEntry, hasRequiredTracks]);

  useEffect(() => {
    if (!attempt || attempt.status !== 'in_progress' || finished || !entryComplete || !media.ready || (!requireVideo && !requireAudio)) return;
    void api.attempts.startProctoring(attempt.id).catch(() => undefined);
  }, [attempt?.id, attempt?.status, finished, entryComplete, media.ready, requireVideo, requireAudio]);

  // One writer per question. A slower response cannot overwrite a newer
  // choice, including when the first request is waiting for session renewal.
  const flushAnswer = useCallback((questionId: string): Promise<void> => {
    const active = pendingSaves.current.get(questionId);
    if (active) return active;
    const run = async () => {
      while (mounted.current && !submittedRef.current && initializedAttempt.current === id) {
        const draft = unsaved.current.get(questionId);
        if (!draft) return;
        try {
          const response = await api.attempts.saveAnswer(id, { question_id: questionId, answer_content: draft.value });
          const saved = unwrap<{ saved_at: string }>(response);
          if (!saved?.saved_at) throw new Error('Missing save acknowledgement');
          if (unsaved.current.get(questionId) === draft) unsaved.current.delete(questionId);
          if (mounted.current && !submittedRef.current) setSavedAt(new Date(saved.saved_at).toLocaleTimeString('vi-VN', { hour12: false }));
        } catch (cause) {
          if (!mounted.current || submittedRef.current) return;
          if (cause instanceof ApiError && ['ATTEMPT_EXPIRED', 'ATTEMPT_NOT_IN_PROGRESS'].includes(cause.code ?? '')) {
            try {
              const current = unwrap<RealAttempt>(await api.attempts.get(id));
              if (terminal(current.status)) { finishAttempt(current.status); return; }
            } catch { /* The pending draft stays in this tab. */ }
          }
          if (unsaved.current.get(questionId) !== draft) continue;
          setSaveWarning(friendlyError(cause, 'Chưa lưu được đáp án.') + ' Hãy giữ tab này mở và thử lưu lại.');
          return;
        }
      }
    };
    setSaving(true);
    const job = run().finally(() => {
      pendingSaves.current.delete(questionId);
      if (!mounted.current || submittedRef.current) return;
      setSaving(pendingSaves.current.size > 0);
      if (!unsaved.current.size) setSaveWarning('');
    });
    pendingSaves.current.set(questionId, job);
    return job;
  }, [id, finishAttempt]);

  const flushPending = useCallback(async () => {
    await Promise.all(Array.from(unsaved.current.keys(), flushAnswer));
  }, [flushAnswer]);

  useEffect(() => {
    const resume = () => { if (!submitInFlight.current) void flushPending(); };
    window.addEventListener('online', resume);
    return () => window.removeEventListener('online', resume);
  }, [flushPending]);

  const submitAttempt = useCallback(async () => {
    if (!attempt || attempt.status !== 'in_progress' || submitInFlight.current || submittedRef.current) return;
    submitInFlight.current = true; setSubmitting(true); setSubmitError(''); setError('');
    try {
      await flushPending();
      if (!mounted.current || submittedRef.current) return;
      if (unsaved.current.size) {
        const warning = 'Chưa nộp bài vì còn đáp án chưa được máy chủ xác nhận. Hãy thử lại trước khi hết giờ.';
        setError(warning); setSubmitError(warning);
        return;
      }
      const response = await api.attempts.submit(attempt.id);
      if (!mounted.current) return;
      const submitted = unwrap<Partial<RealAttempt>>(response);
      if (!submitted.status || !terminal(submitted.status)) throw new Error('Backend chưa xác nhận bài đã nộp. Vui lòng thử lại.');
      finishAttempt(submitted.status);
    } catch (cause) {
      if (!mounted.current || submittedRef.current) return;
      // A generic conflict is not evidence of submission: confirm actual status.
      if (cause instanceof ApiError && (cause.status === 409 || ['ATTEMPT_NOT_IN_PROGRESS', 'ATTEMPT_EXPIRED'].includes(cause.code ?? ''))) {
        try { const current = unwrap<RealAttempt>(await api.attempts.get(attempt.id)); if (terminal(current.status)) { finishAttempt(current.status); return; } } catch { /* Keep retry available. */ }
      }
      const message = friendlyError(cause, 'Không thể nộp bài. Vui lòng thử lại.');
      setSubmitError(message); setError(message);
    } finally {
      submitInFlight.current = false;
      if (mounted.current && !submittedRef.current) setSubmitting(false);
    }
  }, [attempt, finishAttempt, flushPending]);

  // The teacher may have extended the exam since the last check, so ask before submitting.
  const timeUp = useCallback(async () => {
    if (!attempt || checkingDeadline.current || submittedRef.current) return;
    checkingDeadline.current = true;
    try {
      const current = unwrap<RealAttempt>(await api.attempts.get(attempt.id));
      if (!mounted.current || submittedRef.current) return;
      if (terminal(current.status)) { finishAttempt(current.status); return; }
      if (new Date(current.server_deadline_at).getTime() > Date.now()) {
        setAttempt(previous => previous && { ...previous, server_deadline_at: current.server_deadline_at });
        return;
      }
    } catch { /* The server decides expiry again when it receives the submission. */ }
    finally { checkingDeadline.current = false; }
    await submitAttempt();
  }, [attempt, finishAttempt, submitAttempt]);

  useEffect(() => {
    if (!attempt || attempt.status !== 'in_progress' || finished) return;
    const deadline = new Date(attempt.server_deadline_at).getTime();
    const timer = window.setInterval(() => {
      if (submittedRef.current) return;
      const remaining = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
      setSecondsLeft(remaining); if (!remaining) void timeUp();
    }, 1000);
    const cleanup = () => window.clearInterval(timer); resources.current.add(cleanup);
    return () => { cleanup(); resources.current.delete(cleanup); };
  }, [attempt?.id, attempt?.status, attempt?.server_deadline_at, finished, timeUp]);

  useEffect(() => {
    if (!attempt || attempt.status !== 'in_progress' || finished) return;
    let active = true, checking = false;
    const check = async () => {
      if (!active || checking || submittedRef.current || document.visibilityState === 'hidden') return;
      checking = true;
      try { const current = unwrap<RealAttempt>(await api.attempts.get(id)); if (!active) return;
        if (terminal(current.status)) finishAttempt(current.status);
        // The teacher may extend the exam while this attempt is running.
        else if (current.server_deadline_at) setAttempt(previous => previous && previous.server_deadline_at !== current.server_deadline_at ? { ...previous, server_deadline_at: current.server_deadline_at } : previous);
      } catch { /* A network failure does not end an attempt. */ }
      finally { checking = false; }
    };
    const timer = window.setInterval(() => void check(), 15_000);
    window.addEventListener('focus', check); window.addEventListener('pageshow', check);
    const cleanup = () => { active = false; window.clearInterval(timer); window.removeEventListener('focus', check); window.removeEventListener('pageshow', check); };
    resources.current.add(cleanup);
    return () => { cleanup(); resources.current.delete(cleanup); };
  }, [id, attempt?.status, finished, finishAttempt]);

  const sendViolation = useCallback((type: ViolationType) => {
    if (!attempt || attempt.status !== 'in_progress' || submittedRef.current || !entryComplete) return;
    const warningId = recordBrowser(type);
    void api.attempts.violations(attempt.id, { type, severity: severity[type], metadata_json: { source: 'browser' } }).then(response => {
      if (!mounted.current || submittedRef.current) return;
      const result = unwrap<{ locked: boolean; attempt_status?: AttemptStatus }>(response);
      warningDelivery(warningId, 'sent');
      if (result.locked) finishAttempt('terminated');
      else if (terminal(result.attempt_status)) finishAttempt(result.attempt_status);
    }).catch(() => { if (mounted.current && !submittedRef.current) warningDelivery(warningId, 'failed'); });
  }, [attempt?.id, attempt?.status, entryComplete, finishAttempt, recordBrowser, warningDelivery]);

  const [away, setAway] = useState(false);
  useEffect(() => {
    if (!entryComplete || attempt?.status !== 'in_progress' || finished) return;
    const controller = new AbortController();
    const options = { capture: true, signal: controller.signal };
    const syncFocus = () => setAway(document.hidden || !document.hasFocus());
    syncFocus();
    document.addEventListener('visibilitychange', () => {
      syncFocus();
      if (document.hidden) sendViolation('tab_switch');
    }, options);
    window.addEventListener('blur', () => {
      setAway(true);
      sendViolation('window_blur');
    }, { signal: controller.signal });
    window.addEventListener('focus', syncFocus, { signal: controller.signal });

    const block = (event: Event, type: ViolationType) => {
      if (submittedRef.current) return;
      event.preventDefault();
      sendViolation(type);
    };
    for (const name of ['copy', 'cut', 'dragstart']) {
      document.addEventListener(name, event => block(event, 'copy'), options);
    }
    for (const name of ['paste', 'drop']) {
      document.addEventListener(name, event => block(event, 'paste'), options);
    }
    document.addEventListener('contextmenu', event => block(event, 'right_click'), options);
    document.addEventListener('keydown', event => {
      if (submittedRef.current || event.isComposing) return;
      const key = event.key.toLowerCase();
      const inspect = key === 'f12' ||
        ((event.ctrlKey && event.shiftKey || event.metaKey && event.altKey) && ['i','j','c'].includes(key));
      const navigate = (event.ctrlKey || event.metaKey) && ['t','n','l','tab'].includes(key)
        || event.altKey && key === 'tab';
      if (!inspect && !navigate) return;
      event.preventDefault();
      // Navigation is recorded by blur/visibilitychange only if the window actually changes.
      if (inspect && !event.repeat) sendViolation('devtools_open');
    }, options);
    const cleanup = () => controller.abort();
    resources.current.add(cleanup);
    return () => { cleanup(); resources.current.delete(cleanup); };
  }, [attempt?.id, attempt?.status, entryComplete, finished, sendViolation]);
  // For exams without a device gate too, prompt for fullscreen on first entry.
  useEffect(() => {
    if (!exam?.require_fullscreen || !entryComplete || attempt?.status !== 'in_progress' || finished) return;
    const doc = document as Document & { webkitFullscreenElement?: Element };
    const isFull = Boolean(doc.fullscreenElement || doc.webkitFullscreenElement);
    if (isFull) fullscreenHasEntered.current = true;
    setFullscreenBlocked(!isFull);
  }, [attempt?.id, attempt?.status, exam?.require_fullscreen, entryComplete, finished]);

  useEffect(() => {
    if (!attempt || attempt.status !== 'in_progress' || finished) return;
    const onFullscreen = () => {
      if (submittedRef.current) return;
      const doc = document as Document & { webkitFullscreenElement?: Element };
      const full = !!(document.fullscreenElement || doc.webkitFullscreenElement);
      if (full) {
        fullscreenHasEntered.current = true;
        setFullscreenBlocked(false);
        setFullscreenError('');
      } else if (exam?.require_fullscreen && fullscreenHasEntered.current && entryComplete) {
        // Only a real exit *after* successful entry creates a browser violation.
        sendViolation('fullscreen_exit');
        setFullscreenBlocked(true);
      }
    };
    const events = ['fullscreenchange', 'webkitfullscreenchange', 'mozfullscreenchange', 'MSFullscreenChange'];
    events.forEach(event => document.addEventListener(event, onFullscreen));
    const cleanup = () => events.forEach(event => document.removeEventListener(event, onFullscreen));
    resources.current.add(cleanup);
    return () => { cleanup(); resources.current.delete(cleanup); };
  }, [exam?.require_fullscreen, attempt?.id, attempt?.status, finished, entryComplete, sendViolation]);

  function saveAnswer(questionId: string, value: JsonValue) {
    if (!attempt || attempt.status !== 'in_progress' || submittedRef.current || submitInFlight.current || away || fullscreenBlocked || !entryComplete) return;
    setAnswers(current => ({ ...current, [questionId]: value }));
    unsaved.current.set(questionId, { value });
    void flushAnswer(questionId);
  }
  const enterRoom = async () => {
    if (!media.ready || media.busy || submittedRef.current || entryWorking.current || !attempt) return;
    entryWorking.current = true;
    setEntryBusy(true);
    setEntryError('');
    try {
      if (requireVideo) {
        const proofId = await verifyCameraEntry(attempt.exam_id, true, media.captureFrame, setEntryNeutral,
          () => mounted.current && !submittedRef.current, media.withGlasses);
        if (!proofId || !mounted.current || submittedRef.current) return;
        if (!media.hasRequiredTracks()) throw new Error('Thiết bị đã ngắt kết nối. Vui lòng kiểm tra lại.');
        const resumed = unwrap<{ id: string }>(await api.attempts.start(attempt.exam_id, proofId, attempt.id));
        if (resumed.id !== attempt.id) throw new Error('Lượt thi đã thay đổi. Vui lòng tải lại trang.');
      }
      if (submittedRef.current) return;
      if (!confirmDeviceEntry()) throw new Error('Thiết bị chưa sẵn sàng. Vui lòng kiểm tra lại.');
      setEntryState({ attemptId: id, phase: 'complete' });
      if (exam?.require_fullscreen) {
        // Entering the room can involve async identity checks; requesting fullscreen
        // here may lose browser user activation. Ask the student to click explicitly.
        const doc = document as Document & { webkitFullscreenElement?: Element };
        const isFull = Boolean(doc.fullscreenElement || doc.webkitFullscreenElement);
        if (isFull) fullscreenHasEntered.current = true;
        setFullscreenBlocked(!isFull);
      }
    } catch (cause) {
      setEntryError(identityError(cause));
    } finally {
      entryWorking.current = false;
      setEntryBusy(false);
    }
  };
  const toggleFullscreen = () => {
    if (submittedRef.current) return;
    const doc = document as Document & { webkitFullscreenElement?: Element };
    if (doc.fullscreenElement || doc.webkitFullscreenElement) {
      if (!exam?.require_fullscreen) exitFullscreen();
      return;
    }
    setFullscreenError('');
    const element = document.documentElement as HTMLElement & { webkitRequestFullscreen?: () => Promise<void> };
    const request = element.requestFullscreen ?? element.webkitRequestFullscreen;
    if (!request) {
      setFullscreenError('Trình duyệt không hỗ trợ chế độ toàn màn hình. Vui lòng dùng trình duyệt được hỗ trợ.');
      return;
    }
    try {
      // Call the browser API synchronously from the student's click.
      void Promise.resolve(request.call(element)).then(() => {
        if (submittedRef.current) return;
        const current = document as Document & { webkitFullscreenElement?: Element };
        if (!current.fullscreenElement && !current.webkitFullscreenElement) {
          setFullscreenError('Chưa thể bật toàn màn hình. Vui lòng thử lại.');
          return;
        }
        fullscreenHasEntered.current = true;
        setFullscreenBlocked(false);
        setFullscreenError('');
      }).catch(() => {
        if (!submittedRef.current) setFullscreenError('Vui lòng cho phép chế độ toàn màn hình để tiếp tục.');
      });
    } catch {
      setFullscreenError('Chưa thể bật toàn màn hình. Vui lòng thử lại.');
    }
  };
  if (finished || terminal(attempt?.status)) return <div className="workspace-page"><Card role="status"><p>Bài thi đã kết thúc. Đang mở kết quả...</p></Card></div>;
  if (loading) return <div className="workspace-page"><LoadingSkeleton rows={5} /></div>;
  if (error && !attempt) return <div className="workspace-page"><Card><p role="alert">{error}</p></Card></div>;
  if (!attempt || !exam) return null;
  if (entryState.attemptId !== id || entryState.phase === 'pending') return <div className="workspace-page">
    <video ref={attachMonitor} autoPlay muted playsInline className="proctor-stream-hidden" aria-hidden="true" />
    {entryNeutral ? <ExamDeviceSetup neutral={entryNeutral} open verifying media={media} requireVideo={requireVideo}
      requireAudio={requireAudio} onEnter={() => {}} onClose={() => {}} />
      : <Card role="status"><p>Đang khôi phục thiết bị cho lượt thi...</p><LoadingSkeleton rows={3} /></Card>}
  </div>;
  const currentQuestion = attempt.questions[currentIndex];
  const concealed = away || fullscreenBlocked || !entryComplete;
  const locked = concealed || attempt.status !== 'in_progress' || submitting;
  const answeredCount = Object.values(answers).filter(isAnswered).length;
  return <div className="attempt-page">
    {entryComplete && media.ready && <StudentCallResponder attemptId={attempt.id} />}
    <video ref={attachMonitor} autoPlay muted playsInline className="proctor-stream-hidden" aria-hidden="true" />
    <header className="attempt-header" data-camera-avoid><div><h1>{exam.title}</h1></div>
      <div className="attempt-header-actions"><div className="attempt-timer"><span aria-live="polite"><small>Số lần vi phạm</small><strong>{studentWarnings.total}</strong></span><span><small>Thời gian còn lại</small><strong>{formatTime(secondsLeft)}</strong></span></div>
        <Button variant="outline" disabled={locked || exam.require_fullscreen} onClick={toggleFullscreen} aria-label="Toàn màn hình">⛶</Button>
        {(requireVideo || requireAudio) && <Button variant="outline" disabled={locked} onClick={() => setSettingsOpen(true)} aria-label="Cài đặt thiết bị"><Settings className="inline-icon" aria-hidden="true" /></Button>}
        <Button variant="success" disabled={locked} onClick={() => setConfirmOpen(true)}>{submitting ? 'Đang nộp...' : 'Nộp bài'}</Button>
      </div>
    </header>
    {entryComplete && <StudentWarnings state={studentWarnings} visible={!settingsOpen && !confirmOpen && !fullscreenBlocked} />}
    {entryComplete && !finished && requireVideo && gazeCalibrationProgress?.status !== 'READY' && <GazeCalibrationStatus progress={gazeCalibrationProgress} />}
    {entryComplete && !finished && requireVideo && screeningMode && screeningMode !== 'local' && <p role="status" className="camera-processing-mode">
      {{legacy: 'Máy chủ đang phân tích ảnh camera định kỳ. Hệ thống ghi lại buổi thi.',
        server: 'Máy chủ đang phân tích ảnh camera định kỳ.',
        loading: 'Đang tải mô hình giám sát trên thiết bị…',
        calibrating: 'Máy chủ đang nhận ảnh để hiệu chuẩn hướng nhìn.',
        unavailable: 'Giám sát tạm gián đoạn. Hệ thống đang kết nối lại.'}[screeningMode]}
    </p>}
    {media.lostMessage && <div className="device-loss-banner" role="alert">{media.lostMessage}<Button variant="outline" onClick={() => setSettingsOpen(true)}>Kiểm tra thiết bị</Button></div>}
    {saveWarning && !submitError && <div className="device-loss-banner" role="alert">{saveWarning} <Button variant="warning" disabled={saving} onClick={() => void flushPending()}>Thử lưu lại</Button></div>}
    {error && <div className="device-loss-banner" role="alert">{error}{submitError && <Button variant="warning" disabled={submitting} onClick={() => void submitAttempt()}>Thử lại</Button>}</div>}
    {away && !fullscreenBlocked && <p role="status" className="device-loss-banner">Quay lại cửa sổ thi để tiếp tục. Thời gian làm bài vẫn được tính.</p>}
    <div className="attempt-layout" inert={concealed} style={concealed ? { display: 'none' } : undefined}><aside className="question-sidebar"><p>{answeredCount}/{attempt.questions.length} câu đã làm</p><div className="question-index-list">{attempt.questions.map((item, index) => <button key={item.id} disabled={locked} className={index === currentIndex ? 'active' : ''} onClick={() => setCurrentIndex(index)}><span>{index + 1}</span>{isAnswered(answers[item.id]) && <i><Check className="inline-icon" aria-hidden="true" /></i>}</button>)}</div></aside>
      <main className="question-main"><div className="question-main-top"><Badge>{typeLabel(currentQuestion?.type)}</Badge><span>Câu {currentIndex + 1} / {attempt.questions.length}</span>{saving && <span className="save-status">Đang lưu...</span>}{!saving && !saveWarning && savedAt && <span className="save-status saved">Đã lưu lúc {savedAt}</span>}</div>{currentQuestion && <QuestionAnswer attemptId={attempt.id} question={currentQuestion} value={answers[currentQuestion.id]} disabled={locked || fullscreenBlocked || gateOpen} onChange={value => saveAnswer(currentQuestion.id, value)} />}</main>
    </div>
    <div className="attempt-footer" data-camera-avoid><Button variant="outline" disabled={locked || currentIndex === 0} onClick={() => setCurrentIndex(value => value - 1)}><ArrowLeft className="inline-icon" aria-hidden="true" /> Câu trước</Button><span>Thời gian còn lại {formatTime(secondsLeft)}</span><Button variant="outline" disabled={locked || currentIndex >= attempt.questions.length - 1} onClick={() => setCurrentIndex(value => value + 1)}>Câu tiếp theo <ArrowRight className="inline-icon" aria-hidden="true" /></Button></div>
    {entryComplete && (requireVideo || requireAudio) && <FloatingCamera preview={cameraPreview} attemptId={attempt.id} media={media} requireVideo={requireVideo} requireAudio={requireAudio} />}
    {gazeCalibrationEnabled && entryComplete && !finished && <GazeCalibrationPanel sample={gazeCalibrationSample} />}
    <ExamDeviceSetup neutral={entryNeutral} open={gateOpen} media={media} requireVideo={requireVideo} requireAudio={requireAudio} verifying={entryBusy} entryError={entryError} onEnter={() => void enterRoom()} onClose={() => { if (!requireVideo && !requireAudio) setEntryState({ attemptId: id, phase: 'complete' }); }} />
    <ExamDeviceSetup open={settingsOpen && !gateOpen} settings media={media} requireVideo={requireVideo} requireAudio={requireAudio} onEnter={() => { if (media.ready) setSettingsOpen(false); }} onClose={() => setSettingsOpen(false)} />
    <Modal open={confirmOpen} size="small" title="Nộp bài kiểm tra?" onClose={() => { if (!submitting) setConfirmOpen(false); }}><p className="modal-copy">Bạn đã làm <strong>{answeredCount}/{attempt.questions.length}</strong> câu.</p><div className="modal-actions"><Button variant="outline" disabled={submitting} onClick={() => setConfirmOpen(false)}>Tiếp tục làm</Button><Button variant="success" disabled={submitting} onClick={() => { setConfirmOpen(false); void submitAttempt(); }}>Xác nhận nộp bài</Button></div></Modal>
    {fullscreenBlocked && <div className="fullscreen-overlay" role="dialog" aria-modal="true" aria-labelledby="fullscreen-requirement-title"><div className="fullscreen-panel">
      <h2 id="fullscreen-requirement-title">{fullscreenHasEntered.current ? 'Bạn đã thoát chế độ toàn màn hình' : 'Bài thi yêu cầu chế độ toàn màn hình'}</h2>
      <p>{fullscreenHasEntered.current ? 'Bạn đã rời chế độ toàn màn hình. Hãy vào lại để tiếp tục làm bài.' : 'Để bắt đầu làm bài, bạn cần bật chế độ toàn màn hình theo yêu cầu của kỳ thi.'}</p>
      <Button onClick={toggleFullscreen}>{fullscreenHasEntered.current ? 'Vào lại chế độ toàn màn hình' : 'Vào chế độ toàn màn hình'}</Button>
      {fullscreenError && <p role="alert">{fullscreenError}</p>}
    </div></div>}
  </div>;
}

export default function StudentAttemptPage() { return <RealStudentAttemptPage />; }
