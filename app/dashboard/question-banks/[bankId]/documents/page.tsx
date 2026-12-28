'use client';

import { ArrowLeft, ArrowRight, Check, ChevronDown, CircleCheck, FileText, FileUp, ListChecks, Sparkles, Star, TriangleAlert } from 'lucide-react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Badge, Button, Card, Input, LoadingSkeleton, Select, Textarea, Modal } from '@/components/ui';
import { QuestionEditor } from '@/components/teacher/QuestionEditor';
import { ProtectedDocumentImage, QuestionImages } from '@/components/questions/QuestionImages';
import { api, ApiError, apiFetch } from '@/lib/api';
import { DraftQualityReview, type QualityFeedback } from '@/components/teacher/DraftQualityReview';
import { DocumentDraftAnswers, DocumentDuplicateComparison } from '@/components/teacher/DocumentDuplicateComparison';
import { GeneratedQuestionQuality } from '@/components/teacher/GeneratedQuestionQuality';
import { aiErrorMessage } from '@/lib/ai-provider';
import { difficultyLabels, typeLabels, questionTypeLabel, unwrap, type Bank, type SelectionQuestion } from '@/lib/question-selection';
import { DocumentRange, invalidRange } from '@/components/DocumentRange';
import { approvedDraft, needsSourceReview, confirmedDocumentDuplicates, documentError, documentImportReview, documentUploadError, draftProblems, draftSelectionQuestion, normalizeDraftContent, updateDocumentDraft,
  type ConfirmedDocumentDuplicate, type DocumentCapabilities, type DocumentConfiguration, type DocumentDraft, type DocumentSession } from '@/lib/question-documents';

const initialConfig: DocumentConfiguration = { mode: 'import', count: 20, question_type: 'mcq_single', difficulty: 'medium', topic: null, custom_instructions: null };
const guidancePresets = [
  'Ưu tiên câu hỏi tình huống vận dụng thực tế',
  'Tránh hỏi thuộc lòng định nghĩa đơn thuần',
  'Tập trung so sánh, phân biệt khái niệm và bảng biểu',
  'Tạo phương án nhiễu sát kiến thức chuyên môn',
];
const emptyDrafts: DocumentDraft[] = [];
const normalize = normalizeDraftContent;
const steps = ['Tài liệu', 'Cấu hình', 'Duyệt câu hỏi', 'Xác nhận'];
const modes = [
  { value: 'import', label: 'Nhập câu hỏi có sẵn', detail: 'Đọc câu hỏi và đáp án đã có trong tài liệu.', icon: ListChecks },
  { value: 'generate', label: 'Tạo bằng AI', detail: 'Tạo câu hỏi mới dựa trên nội dung tài liệu.', icon: Sparkles },
] as const;
const decisionLabels = { accepted: 'Đạt', edited: 'Cần sửa', rejected: 'Đã loại bỏ' };

export default function DocumentQuestionsPage() {
  const { bankId } = useParams<{ bankId: string }>();
  const [bank, setBank] = useState<(Bank & { questions: SelectionQuestion[] }) | null>(null);
  const [capabilities, setCapabilities] = useState<DocumentCapabilities | null>(null);
  const [document, setDocument] = useState<DocumentSession | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [config, setConfig] = useState<DocumentConfiguration>(initialConfig);
  const [step, setStep] = useState(1);
  const [showPreview, setShowPreview] = useState(false);
  const [showImages, setShowImages] = useState(false);
  const [visibleImages, setVisibleImages] = useState(12);
  const [approvals, setApprovals] = useState<Record<string, string>>({});
  const [keepExcerpts, setKeepExcerpts] = useState(false);
  const [pdfUrl, setPdfUrl] = useState('');
  useEffect(() => {
    if (!file || file.type !== 'application/pdf') { setPdfUrl(''); return; }
    const url = URL.createObjectURL(file);
    setPdfUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);
  const [selected, setSelected] = useState<string[]>([]);
  const [highlightedDraftId, setHighlightedDraftId] = useState<string | null>(null);
  const [confirmedDuplicates, setConfirmedDuplicates] = useState<ConfirmedDocumentDuplicate[]>([]);
  const [comparisonIds, setComparisonIds] = useState<[string, string] | null>(null);
  const [editing, setEditing] = useState<DocumentDraft | null>(null);
  const [improvingDraft, setImprovingDraft] = useState<DocumentDraft | null>(null);
  const [improveInstruction, setImproveInstruction] = useState('');
  const [improveDifficulty, setImproveDifficulty] = useState<DocumentConfiguration['difficulty']>('medium');
  const [quality, setQuality] = useState<Record<string, QualityFeedback>>({});
  const [savingReviews, setSavingReviews] = useState<Set<string>>(new Set());
  const [sourceImage, setSourceImage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [progress, setProgress] = useState('');
  const [imported, setImported] = useState<number | null>(null);
  const [expired, setExpired] = useState(false);
  const working = useRef(false);
  const removedDraftIds = useRef(new Set<string>());
  const alive = useRef(true);
  const stageHeading = useRef<HTMLHeadingElement>(null);
  const previousStep = useRef(step);
  const existing = new Set((bank?.questions ?? []).map(question => normalize(question.content)));
  const drafts = document?.questions ?? emptyDrafts;
  const expiresAt = document?.expires_at;
  const review = useMemo(() => documentImportReview(drafts, selected.filter(id => quality[id]?.decision !== 'rejected'),
    (bank?.questions ?? []).map(question => question.content), document?.images, confirmedDuplicates, approvals),
    [drafts, selected, quality, bank, document?.images, confirmedDuplicates, approvals]);
  const { selection, readyCount, invalidSelection } = review;
  const invalidCount = invalidSelection.length;
  const invalidDraftIds = new Set(invalidSelection.map(draft => draft.id));
  const draftCards = new Map(drafts.map((draft, index) => [draft.id, { draft, number: index + 1, problems: review.problems.get(draft.id) ?? [] }]));
  const comparisonLeft = comparisonIds && draftCards.get(comparisonIds[0]);
  const comparisonRight = comparisonIds && draftCards.get(comparisonIds[1]);
  const complete = !(document?.batches ?? []).some(batch => !batch.complete);
  const remainingParts = document?.batches.filter(batch => !batch.complete).length ?? 0;
  const reviewCounts = {
    accepted: drafts.filter(draft => quality[draft.id]?.decision === 'accepted').length,
    edited: drafts.filter(draft => quality[draft.id]?.decision === 'edited').length,
    rejected: drafts.filter(draft => quality[draft.id]?.decision === 'rejected').length,
    unreviewed: drafts.filter(draft => !quality[draft.id]?.decision).length,
  };
  const importBlockers = [
    ...(busy ? ['Đang xử lý yêu cầu. Vui lòng chờ hoàn tất.'] : []),
    ...(savingReviews.size ? ['Đang lưu đánh giá chất lượng. Vui lòng chờ hoàn tất.'] : []),
    ...(expired ? ['Phiên tài liệu đã hết hạn. Vui lòng tải lại file.'] : []),
    ...(!document?.config ? ['Vui lòng tạo bản nháp trước khi thêm vào ngân hàng.'] : []),
    ...(!selection.length ? ['Chưa chọn câu hỏi nào. Hãy chọn ít nhất một câu hợp lệ để thêm.'] : []),
    ...(invalidCount ? [`Còn ${invalidCount} câu đang chọn chưa hợp lệ.`] : []),
  ];
  const importDisabled = importBlockers.length > 0;
  const generated = document?.config?.mode === 'generate';
  const passedChecks = drafts.filter(draft => draft.quality_check?.status === 'pass').length;
  const flaggedDrafts = drafts.filter(draft => !approvedDraft(draft, approvals) && quality[draft.id]?.decision !== 'rejected');

  useEffect(() => {
    if (previousStep.current === step) return;
    previousStep.current = step;
    stageHeading.current?.focus({ preventScroll: true });
    window.scrollTo({ top: 0 });
  }, [step]);

  useEffect(() => {
    alive.current = true;
    let active = true;
    setLoading(true);
    const saved = new URL(window.location.href).searchParams.get('document');
    void Promise.all([api.questionBanks.get(bankId), api.questionBanks.documentCapabilities(bankId)]).then(async ([response, available]) => {
      if (!active) return;
      setBank(unwrap<Bank & { questions: SelectionQuestion[] }>(response)); setCapabilities(available);
      let session: DocumentSession | null = null;
      if (saved) {
        try { session = await api.questionBanks.document(bankId, saved); }
        catch (cause) {
          if (!active) return;
          setError(documentError(cause, 'Phiên tài liệu không còn khả dụng. Vui lòng tải lại file.'));
          setDocument(null); setStep(1);
          window.history.replaceState(null, '', window.location.pathname);
        }
      }
      if (!active) return;
      if (session) {
        setDocument(session);
        if (session.config) setConfig(session.config);
        setSelected(session.questions.filter(draft => !draft.duplicate && !draftProblems(draft).length && !needsSourceReview(draft)).map(draft => draft.id));
        setImported(session.imported_count ?? null);
        setStep(session.imported_count != null ? 4 : session.questions.length && session.batches.every(batch => batch.complete) ? 3 : 2);
      }
    }).catch(cause => { if (active) setError(documentError(cause, 'Không tải được ngân hàng hoặc phiên tài liệu. Vui lòng mở lại ngân hàng.')); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; alive.current = false; };
  }, [bankId]);
  useEffect(() => {
    if (!expiresAt) { setExpired(false); return; }
    const check = () => setExpired(new Date(expiresAt).getTime() <= Date.now());
    check(); const timer = window.setInterval(check, 30_000);
    return () => window.clearInterval(timer);
  }, [expiresAt]);
  useEffect(() => {
    let active = true; setQuality({});
    if (document?.id) void apiFetch<{ data: Record<string, QualityFeedback> }>(`/question-banks/${bankId}/documents/${document.id}/feedback`)
      .then(r => { if (active) {
        setQuality(r.data);
        setSelected(current => current.filter(id => r.data[id]?.decision !== 'rejected'));
      } }).catch(() => {});
    return () => { active = false; };
  }, [bankId, document?.id]);

  function setSession(session: DocumentSession) {
    setDocument(current => ({ ...session, sections: session.sections ?? current?.sections }));
  }
  function chooseDefaults(session: DocumentSession) {
    setSelected(session.questions.filter(draft => !draft.duplicate && !draftProblems(draft).length && !needsSourceReview(draft)).map(draft => draft.id));
  }
  function chooseAll() {
    const seen = new Set(existing);
    const candidates = documentImportReview(drafts, [], (bank?.questions ?? []).map(question => question.content), document?.images, [], approvals);
    setSelected(drafts.filter(draft => {
      const content = normalize(draft.content);
      if (draft.duplicate || quality[draft.id]?.decision === 'rejected' || candidates.problems.get(draft.id)?.length || seen.has(content)) return false;
      seen.add(content);
      return true;
    }).map(draft => draft.id));
  }
  function draftEditDisabled(id: string) {
    return busy || expired || savingReviews.has(id);
  }
  function openDraftEditor(draft: DocumentDraft, scrollToDraft = false) {
    if (draftEditDisabled(draft.id)) return;
    if (scrollToDraft) {
      const card = window.document.getElementById(`document-draft-${draft.id}`);
      setHighlightedDraftId(draft.id);
      card?.scrollIntoView({ block: 'start', behavior: 'instant' });
      card?.focus({ preventScroll: true });
    }
    setError('');
    setEditing(draft);
  }
  function saveQuality(draft: DocumentDraft, value: QualityFeedback) {
    setQuality(current => ({ ...current, [draft.id]: value }));
    if (value.decision === 'rejected') setSelected(current => current.filter(id => id !== draft.id));
  }
  function reviewSaving(id: string, saving: boolean) {
    setSavingReviews(current => {
      if (current.has(id) === saving) return current;
      const next = new Set(current);
      if (saving) next.add(id); else next.delete(id);
      return next;
    });
  }
  async function upload() {
    if (!file || working.current) return;
    const extension = file.name.split('.').pop()?.toLocaleLowerCase();
    const mime = extension === 'pdf' ? 'application/pdf' : extension === 'docx' ? 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' : null;
    if (!mime || file.type !== mime) { setError('Vui lòng chọn file PDF hoặc DOCX có đúng định dạng.'); return; }
    if (!file.size || file.size > (capabilities?.max_file_bytes ?? 10 * 1024 * 1024)) { setError('Tài liệu phải có dữ liệu và không vượt quá 10 MB.'); return; }
    working.current = true; setBusy(true); setError('');
    try {
      const session = await api.questionBanks.uploadDocument(bankId, file);
      if (!alive.current) return;
      setConfig(initialConfig); setApprovals({}); setKeepExcerpts(false); setDocument(session); setSelected([]); setShowPreview(false); setShowImages(false); setVisibleImages(12);
      setConfirmedDuplicates([]);
      removedDraftIds.current.clear();
      window.history.replaceState(null, '', `${window.location.pathname}?document=${session.id}`);
    } catch (cause) { if (alive.current) setError(documentUploadError(cause)); }
    finally { working.current = false; if (alive.current) setBusy(false); }
  }
  async function reset() {
    if (working.current) return;
    working.current = true; setBusy(true); setError('');
    try {
      if (document && !expired) await api.questionBanks.discardDocument(bankId, document.id);
      setDocument(null); setSelected([]); setFile(null); setConfig(initialConfig); setStep(1); setProgress(''); setImported(null);
      setConfirmedDuplicates([]);
      removedDraftIds.current.clear();
      window.history.replaceState(null, '', window.location.pathname);
    } catch (cause) { setError(documentError(cause, 'Chưa bỏ được phiên tài liệu. Vui lòng thử lại.')); }
    finally { working.current = false; setBusy(false); }
  }
  async function prepare(retryOnly = false) {
    if (!document || working.current || expired) return;
    const requested = retryOnly ? document.config : config;
    if (!requested) return;
    if (invalidRange(document, requested)) { setError('Kiểm tra khoảng trang cần đọc.'); return; }
    if (requested.mode === 'generate' && (!Number.isInteger(requested.count) || requested.count < 1 || requested.count > 100)) {
      setError('Số câu cần là số nguyên từ 1 đến 100.'); return;
    }
    working.current = true; setBusy(true); setError(''); setProgress('Đang chuẩn bị bản nháp…');
    try {
      const cleanedGuidance = requested.custom_instructions?.trim() || null;
      const requestConfig: DocumentConfiguration = {
        ...(requested.page_from ? { page_from: requested.page_from } : {}),
        ...(requested.page_to ? { page_to: requested.page_to } : {}),
        ...(requested.section_title ? { section_title: requested.section_title } : {}),
        mode: requested.mode, count: requested.count, question_type: requested.question_type,
        difficulty: requested.difficulty, topic: requested.topic?.trim() || null,
        ...(cleanedGuidance ? { custom_instructions: cleanedGuidance } : {}),
      };
      setConfig(requestConfig);
      const sameConfig = (left?: DocumentConfiguration | null, right?: DocumentConfiguration | null) =>
        !!left && !!right
        && (left.page_from ?? null) === (right.page_from ?? null)
        && (left.page_to ?? null) === (right.page_to ?? null)
        && (left.section_title ?? null) === (right.section_title ?? null)
        && left.mode === right.mode && left.count === right.count
        && left.question_type === right.question_type && left.difficulty === right.difficulty
        && (left.topic?.trim() || null) === (right.topic?.trim() || null)
        && (left.custom_instructions?.trim() || null) === (right.custom_instructions?.trim() || null);
      const resume = requestConfig.mode === 'generate' && document.batches.some(batch => !batch.complete)
        && (retryOnly || sameConfig(document.config, requestConfig));
      const reviewedIds = new Set([...document.questions.map(question => question.id), ...removedDraftIds.current]);
      if (!resume) removedDraftIds.current.clear();
      if (!resume) setApprovals({});
      let session = resume ? document : await api.questionBanks.prepareDocumentDrafts(bankId, document.id, requestConfig);
      if (!alive.current) return;
      setSession(session);
      let lastFailure: string | null = null;
      for (const batch of session.batches) {
        if (batch.complete) continue;
        setProgress(`Đã xử lý ${session.batches.filter(part => part.complete).length}/${session.batches.length} phần · Đã tạo ${session.questions.length} câu. Đang tạo và kiểm tra câu hỏi ở phần ${batch.index + 1}…`);
        try {
          const next = await api.questionBanks.generateDocumentBatch(bankId, document.id, batch.index);
          if (!alive.current) return;
          session = { ...next, questions: next.questions.filter(question => !removedDraftIds.current.has(question.id))
            .map(question => session.questions.find(old => old.id === question.id) ?? question) };
          setSession(session);
          const remaining = next.batches.find(part => part.index === batch.index);
          if (remaining && !remaining.complete && remaining.error) {
            lastFailure = remaining.error.message;
            if (['AI_RATE_LIMITED', 'AI_AUTH_FAILED', 'AI_NOT_CONFIGURED', 'AI_MODEL_UNSUPPORTED'].includes(remaining.error.code)) break;
          }
        } catch (cause) {
          if (!alive.current) return;
          lastFailure = documentError(cause, 'Phần tài liệu này chưa xử lý được. Bạn có thể thử lại.');
          session = { ...session, batches: session.batches.map(part => part.index === batch.index ? { ...part, error: { code: cause instanceof ApiError ? cause.code ?? 'AI_REQUEST_FAILED' : 'AI_REQUEST_FAILED', message: lastFailure! } } : part) };
          setSession(session);
          // Global quota/auth/model failures will affect every remaining batch.
          if (cause instanceof ApiError && ['AI_RATE_LIMITED', 'AI_AUTH_FAILED', 'AI_NOT_CONFIGURED', 'AI_MODEL_UNSUPPORTED'].includes(cause.code ?? '')) break;
        }
      }
      if (resume) setSelected(session.questions.filter(question => !question.duplicate && !draftProblems(question).length
        && (selected.includes(question.id) || (!reviewedIds.has(question.id) && !needsSourceReview(question)))).map(question => question.id));
      else chooseDefaults(session);
      if (session.questions.length || session.batches.every(batch => batch.complete)) setStep(3);
      if (lastFailure) setError(lastFailure);
      setProgress('');
    } catch (cause) { if (alive.current) setError(documentError(cause, 'Chưa tạo được bản nháp. Các lượt đã hoàn tất được giữ lại để bạn tiếp tục.')); }
    finally { working.current = false; if (alive.current) { setBusy(false); setProgress(''); } }
  }
  async function confirmDraft(draft: DocumentDraft) {
    if (working.current || !document || expired) return;
    working.current = true; setBusy(true); setError('');
    try {
      await apiFetch(`/question-banks/${bankId}/documents/${document.id}/drafts/${draft.id}/confirm`,
        { method: 'POST', body: draft });
      if (!alive.current) return;
      setApprovals(old => ({ ...old, [draft.id]: JSON.stringify(draft) }));
      setSelected(ids => ids.includes(draft.id) ? ids : [...ids, draft.id]);
    } catch (error) { if (alive.current) setError(documentError(error, 'Chưa xác nhận được câu hỏi.')); }
    finally { working.current = false; if (alive.current) setBusy(false); }
  }
  async function checkQuality() {
    if (!document || working.current || expired || savingReviews.size) return;
    working.current = true; setBusy(true); setError(''); setProgress('Đang kiểm tra nguồn, đáp án và chất lượng câu hỏi…');
    try {
      const next = await api.questionBanks.checkDocumentQuality(bankId, document.id, drafts);
      setApprovals({});
      if (alive.current) {
        setSession(next);
        setSelected(current => current.filter(id => next.questions.some(draft => draft.id === id && !draft.duplicate && !needsSourceReview(draft))));
      }
    } catch (cause) { if (alive.current) setError(documentError(cause, 'Chưa kiểm tra được chất lượng. Bản nháp hiện tại được giữ nguyên.')); }
    finally { working.current = false; if (alive.current) { setBusy(false); setProgress(''); } }
  }
  async function regenerate(draft: DocumentDraft) {
    if (!document || working.current || expired) return;
    working.current = true; setBusy(true); setError('');
    try {
      const next = await api.questionBanks.regenerateDocumentDraft(bankId, document.id, draft.id);
      if (needsSourceReview(next) || next.duplicate) setSelected(old => old.filter(id => id !== draft.id));
      setApprovals(old => { const copy = { ...old }; delete copy[draft.id]; return copy; });
      setQuality(current => { const next = { ...current }; delete next[draft.id]; return next; });
      if (alive.current) setDocument(current => current ? { ...current, questions: current.questions.map(question => question.id === draft.id ? next : question) } : current);
    } catch (cause) { if (alive.current) setError(documentError(cause, 'Chưa tạo lại được câu hỏi. Bản nháp hiện tại được giữ nguyên.')); }
    finally { working.current = false; if (alive.current) setBusy(false); }
  }
  function openImproveModal(draft: DocumentDraft) {
    if (draftEditDisabled(draft.id)) return;
    setError('');
    setImprovingDraft(draft);
    setImproveInstruction('');
    setImproveDifficulty(draft.difficulty ?? config.difficulty ?? 'medium');
  }
  async function runImproveSingle() {
    if (!document || !improvingDraft || working.current || expired) return;
    const target = improvingDraft;
    working.current = true; setBusy(true); setError(''); setProgress('Đang dùng Gemini AI cải thiện câu hỏi…');
    try {
      const next = await api.questionBanks.regenerateDocumentDraft(bankId, document.id, target.id, {
        mode: 'improve', current_draft: target,
        instruction: improveInstruction.trim() || null,
        difficulty: improveDifficulty,
      });
      setQuality(current => { const updated = { ...current }; delete updated[target.id]; return updated; });
      setApprovals(current => { const updated = { ...current }; delete updated[target.id]; return updated; });
      if (needsSourceReview(next) || next.duplicate) setSelected(old => old.filter(id => id !== target.id));
      if (alive.current) {
        setDocument(current => current ? { ...current, questions: current.questions.map(question => question.id === target.id ? next : question) } : current);
        if (next.quality_check?.status === 'pass' && !needsSourceReview(next) && !next.duplicate && !draftProblems(next).length) {
          setSelected(current => current.includes(next.id) ? current : [...current, next.id]);
        }
        setImprovingDraft(null);
      }
    } catch (cause) { if (alive.current) setError(documentError(cause, 'Chưa cải thiện được câu hỏi. Bản nháp hiện tại được giữ nguyên.')); }
    finally { working.current = false; if (alive.current) { setBusy(false); setProgress(''); } }
  }
  async function improveAllFlagged() {
    if (!document || working.current || expired || !flaggedDrafts.length) return;
    const targets = [...flaggedDrafts];
    working.current = true; setBusy(true); setError('');
    let improved = 0;
    let lastFailure = '';
    try {
      for (const [index, target] of targets.entries()) {
        if (!alive.current) return;
        setProgress(`Đang dùng Gemini AI cải thiện câu cần xem lại (${index + 1}/${targets.length})…`);
        try {
          const next = await api.questionBanks.regenerateDocumentDraft(bankId, document.id, target.id, {
            mode: 'improve', current_draft: target,
            difficulty: target.difficulty ?? config.difficulty ?? 'medium',
          });
          improved++;
          setQuality(current => { const updated = { ...current }; delete updated[target.id]; return updated; });
          setApprovals(current => { const updated = { ...current }; delete updated[target.id]; return updated; });
          if (needsSourceReview(next) || next.duplicate) setSelected(old => old.filter(id => id !== target.id));
          if (alive.current) {
            setDocument(current => current ? { ...current, questions: current.questions.map(question => question.id === target.id ? next : question) } : current);
            if (next.quality_check?.status === 'pass' && !needsSourceReview(next) && !next.duplicate && !draftProblems(next).length) {
              setSelected(current => current.includes(next.id) ? current : [...current, next.id]);
            }
          }
        } catch (cause) {
          lastFailure = documentError(cause, 'Một số câu chưa cải thiện được. Các câu còn lại được giữ nguyên.');
          if (cause instanceof ApiError && ['AI_RATE_LIMITED', 'AI_AUTH_FAILED', 'AI_NOT_CONFIGURED', 'AI_MODEL_UNSUPPORTED'].includes(cause.code ?? '')) break;
        }
      }
      if (alive.current && lastFailure) setError(improved ? `Đã cải thiện ${improved}/${targets.length} câu. ${lastFailure}` : lastFailure);
    } finally { working.current = false; if (alive.current) { setBusy(false); setProgress(''); } }
  }
  async function importQuestions() {
    if (!document || working.current || importDisabled) return;
    working.current = true; setBusy(true); setError('');
    try {
      const result = await api.questionBanks.importDocumentDrafts(bankId, document.id, selection, keepExcerpts);
      if (alive.current) setImported(result.imported_count);
    } catch (cause) {
      if (alive.current) {
        const duplicates = confirmedDocumentDuplicates(cause, selection);
        if (duplicates.length) {
          setConfirmedDuplicates(current => [...current, ...duplicates]);
          setStep(3);
        } else {
          setError(documentError(cause, 'Chưa thêm được câu hỏi. Bản nháp và lựa chọn hiện tại được giữ nguyên.'));
        }
      }
    }
    finally { working.current = false; if (alive.current) setBusy(false); }
  }

  return <div className="workspace-page question-bank-page document-question-page">
    <div className="document-page-header">
      <nav className="bank-breadcrumb" aria-label="Đường dẫn ngân hàng"><Link href="/dashboard/question-banks">Ngân hàng câu hỏi</Link><span aria-hidden="true">/</span><Link href={`/dashboard/question-banks/${bankId}`}>{bank?.name ?? 'Ngân hàng'}</Link></nav>
      <div className="document-page-title"><span className="document-feature-icon"><FileText aria-hidden="true" /></span><h1>Tạo câu hỏi từ tài liệu</h1></div>
    </div>
    <ol className="document-steps" aria-label="Các bước tạo câu hỏi">{steps.map((label, index) => <li key={label} data-complete={step > index + 1 || imported != null} aria-current={step === index + 1 ? 'step' : undefined}><span>{step > index + 1 || imported != null ? <Check aria-hidden="true" /> : index + 1}</span><strong>{label}</strong></li>)}</ol>
    {error && <Card className="document-notice" role="alert"><TriangleAlert aria-hidden="true" /><p>{error}</p></Card>}
    {expired && imported == null && <Card className="document-notice" role="alert"><TriangleAlert aria-hidden="true" /><p>Phiên tài liệu đã hết hạn. Vui lòng tải lại file.</p><Button variant="outline" disabled={busy} onClick={() => void reset()}>Tải tài liệu mới</Button></Card>}
    {progress && <div className="document-progress" role="status" aria-live="polite"><span className="ui-spinner" aria-hidden="true" />{progress}</div>}
    {document && generated && remainingParts > 0 && !busy && <Card className="document-notice document-partial"><TriangleAlert aria-hidden="true" /><p>Đã tạo {document.questions.length} câu hỏi. {remainingParts} phần chưa xử lý được.</p>
      <div className="document-controls"><Button variant="outline" disabled={expired || savingReviews.size > 0} onClick={() => void prepare(true)}>Thử lại phần lỗi</Button>
        {!!document.questions.length && step !== 3 && <Button variant="outline" onClick={() => setStep(3)}>Xem câu hỏi đã tạo</Button>}</div></Card>}
    {loading ? <LoadingSkeleton rows={4} /> : bank && <>
      {step === 1 && <Card className="document-stage"><h2 ref={stageHeading} tabIndex={-1}>Chọn tài liệu</h2>
        {!document ? <>
          <div className="document-file-row">
            <label className="document-file-picker ui-button ui-button-outline ui-button-md" data-disabled={busy}>
              <Input type="file" aria-label="Chọn tài liệu" aria-describedby="document-file-formats" accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document" disabled={busy} onChange={event => { setFile(event.target.files?.[0] ?? null); setError(''); }} />
              <FileUp aria-hidden="true" />
              <span>{file ? 'Đổi tệp' : 'Chọn tệp'}</span>
            </label>
            {file && <span className="document-file-name">{file.name}</span>}
          </div>
          <p id="document-file-formats" className="field-helper">PDF hoặc DOCX · Tối đa 10 MB · PDF tối đa 200 trang</p>
          <p className="field-helper">Với PDF dạng ảnh quét, hãy nhận dạng văn bản trước khi tải.</p>
          <div className="document-stage-actions"><Button disabled={!file || busy} onClick={() => void upload()}>{busy ? 'Đang đọc tài liệu…' : 'Đọc tài liệu'}<ArrowRight aria-hidden="true" /></Button></div>
        </>
          : <div className="document-fields"><div className="document-summary">
            <div className="document-summary-heading"><strong>{document.filename}</strong><Badge>{(document.file_type ?? document.filename.split('.').pop() ?? '').toUpperCase()}</Badge></div>
            <p className="document-read-success" role="status"><Check className="inline-icon" aria-hidden="true" /> Đã đọc tài liệu thành công</p>
            <div className="document-metadata"><span>{document.character_count.toLocaleString('vi-VN')} ký tự</span>
              {document.page_count != null && <span>{document.page_count.toLocaleString('vi-VN')} trang{document.page_count_estimated ? ' (ước tính)' : ''}</span>}
              <span>{(document.image_count ?? 0).toLocaleString('vi-VN')} hình ảnh</span>
              {document.structured_question_count != null && <span>{document.structured_question_count.toLocaleString('vi-VN')} câu hỏi có cấu trúc được phát hiện</span>}</div>
          </div>
            {document.warnings.map(warning => <p className="document-warning" key={warning}>{warning}</p>)}
            <div className="document-controls"><Button variant="outline" aria-expanded={showPreview} onClick={() => setShowPreview(value => !value)}>Xem trước nội dung</Button>
              {!!document.images?.length && <Button variant="outline" aria-expanded={showImages} onClick={() => setShowImages(value => !value)}>Xem hình ảnh</Button>}</div>
            {showPreview && <label>Xem trước nội dung<Textarea rows={12} readOnly value={document.preview_text ?? document.sections?.map(item => item.text).join('\n').slice(0, 1000) ?? ''} /></label>}
            {showImages && !expired && <><div className="document-image-gallery">{document.images?.slice(0, visibleImages).map((image, index) => <figure key={image.id}>
              <ProtectedDocumentImage path={image.temp_url} alt={`Hình ảnh trong tài liệu ${index + 1}`} />
              <figcaption>{image.page ? `Trang ${image.page}` : 'Tài liệu Word'}{image.question_number != null ? ` · Câu ${image.question_number}` : ' · Chưa xác định câu hỏi'}</figcaption></figure>)}</div>
              {(document.images?.length ?? 0) > visibleImages && <Button variant="outline" onClick={() => setVisibleImages(value => value + 12)}>Xem thêm hình ảnh</Button>}</>}
            <p className="field-helper">Phiên tài liệu có hiệu lực 2 giờ. Nội dung nguồn được xóa sau khi nhập thành công.</p>
            <div className="document-stage-actions"><Button variant="outline" disabled={busy} onClick={() => void reset()}>Đổi tài liệu</Button><Button disabled={busy || expired} onClick={() => { setError(''); setStep(2); }}>Tiếp tục cấu hình<ArrowRight aria-hidden="true" /></Button></div></div>}
      </Card>}

      {step === 2 && document && <div className="document-config-layout">
        <Card className="document-stage">
          <h2 ref={stageHeading} tabIndex={-1}>Cấu hình câu hỏi</h2>
          <fieldset className="document-mode-fieldset" disabled={busy || expired}>
            <legend>Cách xử lý tài liệu</legend>
            <div className="document-mode-options">{modes.map(({ value, label, detail, icon: Icon }) => <label key={value} className="document-mode-option">
              <span className="document-feature-icon"><Icon aria-hidden="true" /></span>
              <input type="radio" name="document-mode" value={value} checked={config.mode === value} aria-label={label}
                aria-describedby={`document-mode-${value}`} disabled={value === 'generate' && !capabilities?.generation_available}
                onChange={() => { setError(''); setConfig(current => ({ ...current, mode: value })); }} />
              <strong>{label}</strong>
              <span className="document-mode-description" id={`document-mode-${value}`}>{detail}</span>
            </label>)}</div>
          </fieldset>
          {capabilities && !capabilities.generation_available && <p className="document-inline-note">{capabilities.provider_status?.error?.code && capabilities.provider_status.error.code !== 'AI_NOT_CONFIGURED' ? aiErrorMessage(capabilities.provider_status.error.code) : 'Chức năng tạo bằng AI chưa được cấu hình.'} Bạn vẫn có thể nhập câu hỏi có sẵn từ tài liệu.</p>}
          <div className="document-fields">
            <DocumentRange book={document} value={config} disabled={busy || expired} onChange={range =>
              setConfig(old => ({ ...old, page_from: range.page_from, page_to: range.page_to, section_title: range.section_title }))} />
            {config.mode === 'import' ? <details className="document-source">
              <summary>Xem mẫu định dạng câu hỏi</summary>
              <div className="document-format-example">Câu 1. Nội dung câu hỏi…<br />A. Phương án thứ nhất<br />B. Phương án thứ hai<br />Đáp án: B</div>
            </details> : <div className="document-generation-fields">
              <label>Số câu<Input type="number" min={1} max={100} value={config.count} disabled={busy || expired} onChange={event => setConfig(current => ({ ...current, count: Number(event.target.value) }))} /></label>
              <label>Loại câu hỏi<Select value={config.question_type} disabled={busy || expired} onChange={event => setConfig(current => ({ ...current, question_type: event.target.value as DocumentConfiguration['question_type'] }))}>{Object.entries(typeLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</Select></label>
              <label>Độ khó<Select value={config.difficulty} disabled={busy || expired} onChange={event => setConfig(current => ({ ...current, difficulty: event.target.value as DocumentConfiguration['difficulty'] }))}>{Object.entries(difficultyLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</Select></label>
            </div>}
            <label>Nhãn chủ đề trong ngân hàng<Input maxLength={255} value={config.topic ?? ''} disabled={busy || expired} placeholder="Không bắt buộc" onChange={event => setConfig(current => ({ ...current, topic: event.target.value || null }))} /></label>
            {config.mode === 'generate' && (
              <div className="document-guidance-field">
                <label>Yêu cầu bổ sung cho AI (tùy chọn)
                  <Textarea rows={2} maxLength={500} value={config.custom_instructions ?? ''} disabled={busy || expired}
                    placeholder="Ví dụ: Tập trung vào chương 2, ưu tiên tình huống vận dụng thực tế, tránh câu hỏi thuộc lòng..."
                    onChange={event => setConfig(current => ({ ...current, custom_instructions: event.target.value || null }))} />
                </label>
                <div className="document-guidance-presets" aria-label="Gợi ý yêu cầu cho AI">
                  {guidancePresets.map(preset => (
                    <button key={preset} type="button" className="document-preset-chip" disabled={busy || expired}
                      onClick={() => setConfig(current => {
                        const existingText = current.custom_instructions?.trim() ?? '';
                        if (existingText.includes(preset)) return current;
                        const next = existingText ? `${existingText}. ${preset}` : preset;
                        return { ...current, custom_instructions: next.slice(0, 500) };
                      })}>+ {preset}</button>
                  ))}
                </div>
              </div>
            )}
            {!!document.questions.length && !complete && <p className="document-inline-note">Đã tạo {document.questions.length}/{config.count} câu. Bạn có thể tiếp tục các lượt còn lại.</p>}
          </div>
          <div className="document-stage-actions"><Button variant="outline" disabled={busy} onClick={() => { setError(''); setStep(1); }}><ArrowLeft aria-hidden="true" />Quay lại tài liệu</Button>
            <Button disabled={busy || expired || invalidRange(document, config) || (config.mode === 'generate' && !capabilities?.generation_available)} onClick={() => void prepare()}>{busy ? 'Đang xử lý…' : config.mode === 'import' ? 'Đọc câu hỏi có sẵn' : !complete ? 'Tiếp tục tạo câu hỏi' : 'Tạo bản nháp'}{config.mode === 'generate' ? <Sparkles aria-hidden="true" /> : <ArrowRight aria-hidden="true" />}</Button></div>
        </Card>
        <aside className="document-config-context" aria-label="Tài liệu nguồn">
          <Card className="document-context-card">
            <h3>Tài liệu nguồn</h3>
            <div className="document-context-file"><span className="document-feature-icon"><FileText aria-hidden="true" /></span><strong>{document.filename}</strong></div>
            <dl className="document-context-facts">
              {document.page_count != null && <div><dt>Trang{document.page_count_estimated ? ' (ước tính)' : ''}</dt><dd>{document.page_count.toLocaleString('vi-VN')}</dd></div>}
              <div><dt>Ký tự</dt><dd>{document.character_count.toLocaleString('vi-VN')}</dd></div>
              <div><dt>Hình ảnh</dt><dd>{(document.image_count ?? 0).toLocaleString('vi-VN')}</dd></div>
              {document.structured_question_count != null && <div><dt>Câu có cấu trúc</dt><dd>{document.structured_question_count.toLocaleString('vi-VN')}</dd></div>}
            </dl>
            {config.mode === 'generate' && <p className="field-helper">AI tạo bản nháp theo từng phần của tài liệu. Giảng viên duyệt trước khi lưu.</p>}
            {!!document.image_count && <p className="field-helper">{capabilities?.vision_available ? 'AI có thể phân tích hình ảnh.' : 'AI sẽ chỉ dùng nội dung văn bản.'}</p>}
            {!!document.image_count && !capabilities?.vision_available && <p className="document-warning">AI vẫn có thể tạo câu hỏi từ phần văn bản đủ thông tin; câu có hình đính kèm sẽ được đánh dấu để bạn kiểm tra thủ công.</p>}
          </Card>
        </aside>
      </div>}

      {step === 3 && document && <>
        <Card className="document-review-heading">
          <div className="document-review-toolbar">
            <div><h2 ref={stageHeading} tabIndex={-1}>Duyệt {drafts.length} câu hỏi đề xuất</h2><p className="field-helper">Các câu đang ở dạng bản nháp.</p></div>
            <div className="document-controls">
              {generated && flaggedDrafts.length > 0 && <Button variant="outline" disabled={busy || expired || savingReviews.size > 0} onClick={() => void improveAllFlagged()}><Sparkles aria-hidden="true" />Cải thiện {flaggedDrafts.length} câu cần xem lại</Button>}
              {generated && <Button variant="outline" disabled={busy || expired || !drafts.length || savingReviews.size > 0} onClick={() => void checkQuality()}><ListChecks aria-hidden="true" />Kiểm tra chất lượng</Button>}
              <Button variant="outline" disabled={busy || expired} onClick={chooseAll}>{generated ? 'Chọn các câu đã đạt hoặc đã xác nhận' : 'Chọn tất cả'}</Button>
              <Button variant="ghost" disabled={busy} onClick={() => setSelected([])}>Bỏ chọn tất cả</Button>
            </div>
          </div>
          {generated && <div className="document-check-summary">
            <span>Kiểm tra tự động</span><Badge tone="success">{passedChecks} đạt</Badge><Badge tone="warning">{drafts.length - passedChecks} cần xem lại</Badge>
            {document.quality_summary && <span>Nguồn đã dùng {new Set(drafts.map(draft => draft.source_chunk_id)).size}/{document.quality_summary.source_ids_planned.length} phần đã chọn · Phạm vi có {document.eligible_chunks ?? document.quality_summary.source_ids_planned.length} phần</span>}
          </div>}
          {document.warnings.map(warning => <p className="document-warning" key={warning}>{warning}</p>)}
          {!drafts.length && <p>Phần nguồn chưa đủ căn cứ để tạo câu hỏi. Hãy bổ sung tài liệu hoặc chọn nội dung khác.</p>}
        </Card>
        <div className="document-review-layout">
          <div className="document-draft-list">{drafts.map((draft, index) => {
            const problems = review.problems.get(draft.id) ?? [];
            const feedback = quality[draft.id];
            const unconfirmed = !approvedDraft(draft, approvals);
            const pages = draft.source_pages?.length ? draft.source_pages : draft.source_page ? [draft.source_page] : [];
            const rejected = feedback?.decision === 'rejected';
            const checked = !rejected && selected.includes(draft.id);
            const duplicates = review.duplicates.get(draft.id);
            const assessmentLabel = feedback?.decision ? decisionLabels[feedback.decision] : feedback?.quality_rating ? `${feedback.quality_rating}/5` : null;
            return <Card id={`document-draft-${draft.id}`} role="group" aria-label={`Câu ${index + 1}`} tabIndex={-1} className="document-draft-card" data-selected={checked}
              data-review-target={highlightedDraftId === draft.id && invalidDraftIds.has(draft.id)} key={draft.id}>
              <div className="document-draft-heading">
                <label className="document-draft-select"><input id={`document-draft-selection-${draft.id}`} className="ui-checkbox" type="checkbox" disabled={busy || expired || rejected || unconfirmed} aria-label={`Chọn câu đề xuất ${index + 1}`} checked={checked} onChange={event => setSelected(current => event.target.checked ? [...current, draft.id] : current.filter(id => id !== draft.id))} /><strong>Câu {index + 1}</strong></label>
                <p className="question-row-meta"><Badge className="question-type" data-type={draft.type}>{questionTypeLabel(draft.type)}</Badge>{draft.difficulty && <span className="question-difficulty" data-difficulty={draft.difficulty}>{difficultyLabels[draft.difficulty]}</span>}{draft.topic && <span>{draft.topic}</span>}<span>{Number(draft.default_points)} điểm</span></p>
              </div>
              <div className="document-draft-main">
                <h3 className="document-draft-content">{draft.content}</h3>
                {!expired && <QuestionImages images={draft.images?.map(image => ({ ...image, preview_url: image.temp_url }))} />}
                {!expired && !!draft.images?.length && <div className="document-controls">{draft.images.map((image, imageIndex) => <Button key={image.id} variant="outline" onClick={() => setSourceImage(image.temp_url)}>Xem hình nguồn {imageIndex + 1}</Button>)}</div>}
                {draft.warning_codes?.includes('IMAGE_REQUIRES_VISION') && <p className="document-warning"><TriangleAlert className="inline-icon" aria-hidden="true" /> Hình ảnh chưa được AI phân tích. Hãy kiểm tra hình và đáp án trước khi nhập.</p>}
                <DocumentDraftAnswers draft={draft} />
                {generated && <GeneratedQuestionQuality check={draft.quality_check} selectedDifficulty={draft.difficulty}
                  onImprove={() => openImproveModal(draft)} improveDisabled={draftEditDisabled(draft.id)} />}
                {problems.map(problem => <p className="document-warning" key={problem}><TriangleAlert className="inline-icon" aria-hidden="true" /> {problem}</p>)}
                {!!duplicates?.length && <ul className="document-duplicate-list">
                  {duplicates.map(({ otherDraftId, kind }) => {
                    const other = draftCards.get(otherDraftId)!;
                    return <li key={otherDraftId}>
                      <p className="document-warning"><TriangleAlert className="inline-icon" aria-hidden="true" /> {kind === 'exact' ? 'Trùng nội dung với' : 'Gần trùng với'} <strong>Câu {other.number}</strong>.</p>
                      <Button type="button" size="sm" variant="outline" aria-label={`So sánh với Câu ${other.number}`}
                        onClick={() => setComparisonIds([draft.id, otherDraftId])}>So sánh</Button>
                    </li>;
                  })}
                </ul>}
                {generated && needsSourceReview(draft) && !rejected && (
                  unconfirmed ? <Button variant="outline" size="sm" disabled={draftEditDisabled(draft.id) || !!draftProblems(draft).length || !!draft.quality_check?.flags.includes('POTENTIAL_DUPLICATE')}
                    onClick={() => void confirmDraft(draft)}>Tôi đã đối chiếu nguồn và xác nhận câu {index + 1}</Button>
                    : <p role="status">Đã xác nhận bản này. Sửa câu sẽ cần duyệt lại.</p>
                )}
                <details className="document-source document-source-box" open={unconfirmed || undefined}>
                  <summary className="document-disclosure-toggle">
                    <FileText aria-hidden="true" />
                    <span><strong>{draft.explanation ? 'Giải thích và đoạn nguồn' : 'Đoạn nguồn'}</strong>
                      <small>{[...new Set([pages.length ? `Trang ${pages.join(', ')}` : '', pages.length && /^Trang \d+/.test(draft.source_section) ? '' : draft.source_section].filter(Boolean))].join(' · ') || 'Tài liệu đã tải'}{draft.images?.length ? ` · ${draft.images.length} hình đi kèm` : ''}</small>
                    </span>
                    <ChevronDown className="document-disclosure-chevron" aria-hidden="true" />
                  </summary>
                  <div className="document-disclosure-body">
                    {draft.explanation && <p className="document-answer"><strong>Giải thích:</strong> {draft.explanation}</p>}
                    <blockquote>{draft.source_excerpt}</blockquote>
                    {pdfUrl && <div className="document-controls">{pages.map(n => <a key={n} href={`${pdfUrl}#page=${n}`}
                      target="_blank" rel="noopener noreferrer">Mở trang {n} ↗</a>)}</div>}
                  </div>
                </details>
              </div>
              <div className="document-draft-tools">
                {generated && <details className="document-draft-assessment">
                  <summary className="document-disclosure-toggle">
                    <Star aria-hidden="true" />
                    <span>Đánh giá chất lượng</span>
                    {assessmentLabel && <small>{assessmentLabel}</small>}
                    <ChevronDown className="document-disclosure-chevron" aria-hidden="true" />
                  </summary>
                  <div className="document-disclosure-body">
                    <DraftQualityReview key={`${draft.id}:${draft.content}`} initial={feedback}
                      onSaved={value => saveQuality(draft, value)}
                      onSavingChange={value => reviewSaving(draft.id, value)}
                      path={`/question-banks/${bankId}/documents/${document.id}/drafts/${draft.id}/feedback`} disabled={busy || expired} />
                  </div>
                </details>}
                <div className="draft-question-actions document-controls" role="group" aria-label={`Thao tác câu ${index + 1}`}>
                  <Button variant="outline" className="document-draft-edit" disabled={draftEditDisabled(draft.id)} onClick={() => openDraftEditor(draft)}>Sửa</Button>
                  {generated && <Button variant="outline" disabled={busy || expired || savingReviews.has(draft.id)} onClick={() => void regenerate(draft)}>Tạo lại câu này</Button>}
                  <Button variant="ghost" disabled={busy || expired || savingReviews.has(draft.id)} onClick={() => { removedDraftIds.current.add(draft.id); setDocument(current => current ? { ...current, questions: current.questions.filter(question => question.id !== draft.id) } : current); setSelected(current => current.filter(id => id !== draft.id)); }}>Bỏ</Button>
                </div>
              </div>
            </Card>;
          })}</div>
          <Card className="document-review-actions">
            <h3>Thêm vào ngân hàng</h3>
            <div className="document-review-summary" aria-live="polite"><strong>Đã chọn: {selection.length}</strong><strong>Sẵn sàng thêm: {readyCount}</strong>
              {generated && <div className="document-review-counts"><span>Đạt: {reviewCounts.accepted}</span><span>Cần sửa: {reviewCounts.edited}</span><span>Loại bỏ: {reviewCounts.rejected}</span><span>Chưa đánh giá: {reviewCounts.unreviewed}</span></div>}
            </div>
            {generated && <p className="field-helper">Đánh giá chất lượng là tùy chọn. Câu được chọn cần có nội dung và đáp án hợp lệ.</p>}
            {remainingParts > 0 && <p className="document-warning">Còn {remainingParts} phần chưa xử lý xong. Bạn có thể thử lại phần lỗi hoặc tiếp tục thêm {readyCount} câu hợp lệ đã tạo. Nhập thành công sẽ kết thúc phiên tài liệu.</p>}
            {importBlockers.length > 0 && <div id="document-import-blockers" role="status" tabIndex={-1}>
              {importBlockers.map(reason => <p className="document-warning" key={reason}>{reason}</p>)}
              {invalidCount > 0 && <ul className="document-invalid-questions" aria-label="Các câu chưa hợp lệ">
                {invalidSelection.map(draft => {
                  const number = draftCards.get(draft.id)!.number;
                  return <li key={draft.id}><Button type="button" size="sm" variant="outline" aria-label={`Sửa Câu ${number}`} aria-haspopup="dialog"
                    disabled={draftEditDisabled(draft.id)} onClick={() => openDraftEditor(draft, true)}>Câu {number}</Button></li>;
                })}
              </ul>}
            </div>}
            <div className="document-review-buttons">
              <div className="document-mobile-add-bar">
                {importDisabled && <a className="document-add-hint" href="#document-import-blockers">Xem lý do</a>}
                <Button disabled={importDisabled} aria-describedby={importDisabled ? 'document-import-blockers' : undefined} onClick={() => { if (!importDisabled) { setError(''); setStep(4); } }}>Tiếp tục thêm {readyCount} câu<ArrowRight aria-hidden="true" /></Button>
              </div>
              <Button variant="outline" disabled={busy || savingReviews.size > 0} onClick={() => { setError(''); setStep(2); }}><ArrowLeft aria-hidden="true" />Quay lại cấu hình</Button></div>
          </Card>
        </div>
      </>}

      {step === 4 && <Card className="document-stage document-confirm"><h2 ref={stageHeading} tabIndex={-1}>Thêm vào ngân hàng</h2>
        {imported != null ? <div className="document-fields"><div className="document-success"><CircleCheck aria-hidden="true" /><p role="status">Đã thêm {imported} câu vào ngân hàng “{bank.name}”.</p></div><div className="document-stage-actions"><Button variant="outline" onClick={() => void reset()}>Nhập tài liệu khác</Button><Link className="bank-open-link" href={`/dashboard/question-banks/${bankId}`}>Mở ngân hàng</Link></div></div>
          : <div className="document-fields"><div className="document-summary"><strong>{selection.length} câu hỏi · {bank.name}</strong></div><label><input type="checkbox" className="ui-checkbox" disabled={busy} checked={keepExcerpts}
              onChange={event => setKeepExcerpts(event.target.checked)} /> Lưu thêm tối đa 600 ký tự trích dẫn cho mỗi câu</label>
            <p className="field-helper">Mặc định chỉ lưu tên tệp, mã đối chiếu, vị trí nguồn và thông tin duyệt. Chỉ người quản lý ngân hàng có quyền tra cứu.</p>
            <p>Vui lòng xác nhận rằng bạn đã kiểm tra nội dung, phương án và đáp án của các câu đang chọn.</p>
            {remainingParts > 0 && <p className="document-warning">Còn {remainingParts} phần chưa xử lý xong. Xác nhận sẽ chỉ thêm {readyCount} câu đang chọn và kết thúc phiên; các phần chưa xong sẽ không được nhập. Quay lại xem câu hỏi nếu bạn muốn thử lại phần lỗi trước.</p>}
            {importBlockers.length > 0 && <div id="document-import-blockers" role="status" tabIndex={-1}>{importBlockers.map(reason => <p className="document-warning" key={reason}>{reason}</p>)}</div>}
            <div className="document-stage-actions"><Button variant="outline" disabled={busy} onClick={() => { setError(''); setStep(3); }}><ArrowLeft aria-hidden="true" />Quay lại xem câu hỏi</Button>
              <div className="document-mobile-add-bar">
                {importDisabled && !busy && <a className="document-add-hint" href="#document-import-blockers">Xem lý do</a>}
                <Button disabled={importDisabled} aria-describedby={importDisabled ? 'document-import-blockers' : undefined} onClick={() => void importQuestions()}>{busy ? 'Đang thêm…' : `Thêm ${readyCount} câu vào ngân hàng`}<Check aria-hidden="true" /></Button>
              </div>
            </div></div>}
      </Card>}
    </>}
    {comparisonLeft && comparisonRight && <DocumentDuplicateComparison questions={[comparisonLeft, comparisonRight]}
      disabled={busy || expired} onClose={() => setComparisonIds(null)} onKeep={(keepId, uncheckId) => {
        setSelected(current => current.filter(id => id !== uncheckId));
        setComparisonIds(null);
        requestAnimationFrame(() => window.document.getElementById(`document-draft-selection-${keepId}`)?.focus());
      }} />}
    <Modal open={!!improvingDraft} title="Cải thiện câu hỏi bằng Gemini AI" onClose={() => { if (!busy) setImprovingDraft(null); }}>
      {improvingDraft && <div className="document-improve-form">
        <p className="field-helper">AI sẽ dựa vào bản bạn vừa sửa và tài liệu gốc. Kết quả sẽ thay thế câu hỏi hiện tại. Hãy kiểm tra lại trước khi thêm vào ngân hàng.</p>
        <label>Độ khó mục tiêu
          <Select value={improveDifficulty} disabled={busy} onChange={event => setImproveDifficulty(event.target.value as DocumentConfiguration['difficulty'])}>
            {Object.entries(difficultyLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </Select>
        </label>
        <label>Hướng dẫn thêm cho AI (tùy chọn)
          <Textarea rows={3} maxLength={400} value={improveInstruction} disabled={busy}
            placeholder="Ví dụ: Chuyển thành tình huống thực tế, làm rõ đáp án đúng, nâng cấp phương án nhiễu..."
            onChange={event => setImproveInstruction(event.target.value)} />
        </label>
        <div className="document-stage-actions">
          <Button variant="outline" disabled={busy} onClick={() => setImprovingDraft(null)}>Hủy</Button>
          <Button disabled={busy} onClick={() => void runImproveSingle()}><Sparkles aria-hidden="true" />{busy ? 'Đang cải thiện…' : 'Cải thiện ngay'}</Button>
        </div>
      </div>}
    </Modal>
    <Modal open={!!sourceImage} title="Hình nguồn" size="extra-large" onClose={() => setSourceImage(null)}>{sourceImage && <ProtectedDocumentImage path={sourceImage} alt="Hình ảnh nguồn tài liệu" />}</Modal>
    {editing && <QuestionEditor key={editing.id} documentImages={document?.images} question={draftSelectionQuestion(editing, bankId)} onClose={() => setEditing(null)} onSaveDraft={edited => {
      const next = updateDocumentDraft(editing, edited, document?.images);
      setApprovals(old => { const copy = { ...old }; delete copy[editing.id]; return copy; });
      if (needsSourceReview(next)) setSelected(ids => ids.filter(id => id !== editing.id));
      if (next.images?.length && !capabilities?.vision_available) next.warning_codes = ['IMAGE_REQUIRES_VISION'];
      setDocument(current => current ? { ...current, questions: current.questions.map(question => question.id === editing.id ? next : question) } : current);
      setEditing(null);
    }} />}
  </div>;
}
