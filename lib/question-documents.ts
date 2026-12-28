import { ApiError } from './api';
import { aiErrorMessage, type AIProviderStatus } from './ai-provider';
import type { QuestionDifficulty, QuestionType } from '@/types';
import type { SelectionQuestion } from './question-selection';
import { nearDuplicateQuestion, type DraftQualityCheck, type DocumentQualitySummary } from './question-quality';

export type DocumentImage = { id: string; page: number | null; position: Record<string, unknown> | null;
  nearby_paragraph: string; nearest_section?: string; question_number: number | null; mime_type: string; byte_count: number; temp_url: string };

export type DocumentDraft = {
  id: string; content: string; type: QuestionType; difficulty: QuestionDifficulty | null;
  topic: string | null; default_points: number | string; options: string[]; answers: string[];
  explanation: string; source_page: number | null; source_pages?: number[]; source_section: string;
  source_chunk_id: string; source_excerpt: string; warnings: string[]; duplicate: boolean;
  images?: DocumentImage[]; warning_codes?: string[];
  quality_check?: DraftQualityCheck | null;
};
export type DocumentSession = {
  id: string; filename: string; expires_at: string; character_count: number; warnings: string[];
  eligible_chunks?: number; section_titles?: string[];
  sections?: { text: string; page: number | null; label: string }[];
  questions: DocumentDraft[]; batches: { index: number; count: number; complete: boolean; error?: { code: string; message: string } | null; generated_count?: number }[];
  config?: DocumentConfiguration | null; imported_count?: number | null;
  quality_summary?: DocumentQualitySummary;
  file_type?: string; page_count?: number | null; page_count_estimated?: boolean;
  image_count?: number; images?: DocumentImage[]; preview_text?: string;
  structured_question_count?: number | null; structure_parsed?: boolean;
};
export type DocumentScope = { page_from?: number; page_to?: number; section_title?: string };
export type DocumentConfiguration = DocumentScope & {
  mode: 'import' | 'generate'; count: number; question_type: QuestionType;
  difficulty: QuestionDifficulty; topic: string | null;
  custom_instructions?: string | null;
};
export type RegenerateDraftOptions = {
  mode?: 'regenerate' | 'improve';
  current_draft?: DocumentDraft;
  instruction?: string | null;
  difficulty?: QuestionDifficulty | null;
};
export type DocumentCapabilities = {
  generation_available: boolean; provider_status?: AIProviderStatus; supports_text?: boolean;
  vision_available?: boolean; supports_custom_instructions?: boolean; supports_ai_improve?: boolean;
  max_file_bytes: number; max_questions: number; formats: string[];
};

export function draftSelectionQuestion(draft: DocumentDraft, bankId: string): SelectionQuestion {
  return { id: draft.id, question_bank_id: bankId, content: draft.content, type: draft.type,
    difficulty: draft.difficulty, topic: draft.topic, default_points: Number(draft.default_points), is_active: true,
    options_json: { options: draft.options }, correct_answer_json: draft.type === 'mcq_multi' ? { answers: draft.answers } : { answer: draft.answers[0] ?? '' },
    explanation: draft.explanation, images: draft.images?.map(image => ({ ...image, preview_url: image.temp_url })) };
}

export function updateDocumentDraft(original: DocumentDraft, edited: SelectionQuestion, documentImages: DocumentImage[] = []): DocumentDraft {
  const source = edited.options_json;
  const options = source && typeof source === 'object' && !Array.isArray(source) && Array.isArray(source.options)
    ? source.options.filter((option): option is string => typeof option === 'string') : [];
  const correct = edited.correct_answer_json;
  const answer = correct && typeof correct === 'object' && !Array.isArray(correct) ? correct.answer ?? correct.answers : null;
  return { ...original, content: edited.content, type: edited.type, difficulty: edited.difficulty,
    topic: edited.topic, default_points: edited.default_points, options: edited.type.startsWith('mcq_') ? options : [],
    answers: Array.isArray(answer) ? answer.map(String) : typeof answer === 'string' && answer ? [answer] : [],
    explanation: edited.explanation ?? '', warnings: [],
    duplicate: normalizeDraftContent(original.content) === normalizeDraftContent(edited.content) ? original.duplicate : false,
    quality_check: original.quality_check ? { ...original.quality_check, status: 'review', flags: ['EDITED_AFTER_CHECK'], grounded: null, assessed_difficulty: null } : undefined,
    images: edited.images?.map(image => [...documentImages, ...(original.images ?? [])].find(item => item.id === image.id))
      .filter((image): image is DocumentImage => !!image) ?? original.images };
}

export function draftProblems(draft: DocumentDraft): string[] {
  const problems: string[] = [];
  if (!draft.content.trim()) problems.push('Nội dung câu hỏi trống.');
  if (draft.content.length > 12000) problems.push('Nội dung câu hỏi không được vượt 12.000 ký tự.');
  if (!['mcq_single', 'mcq_multi', 'essay'].includes(draft.type)) problems.push('Loại câu hỏi không được hỗ trợ.');
  if (!Number.isFinite(Number(draft.default_points)) || Number(draft.default_points) <= 0 || Number(draft.default_points) > 9999.99)
    problems.push('Điểm mặc định cần lớn hơn 0 và không vượt 9999.99.');
  if (Math.abs(Number(draft.default_points) * 100 - Math.round(Number(draft.default_points) * 100)) > 1e-6)
    problems.push('Điểm mặc định chỉ dùng tối đa hai chữ số thập phân.');
  if ((draft.topic?.length ?? 0) > 255) problems.push('Chủ đề không được vượt 255 ký tự.');
  if (draft.explanation.length > 12000) problems.push('Giải thích không được vượt 12.000 ký tự.');
  if (draft.type.startsWith('mcq_')) {
    if (draft.options.length < 2 || draft.options.length > 12 || draft.options.some(option => !option.trim() || option.length > 4000)
      || new Set(draft.options.map(option => option.trim().toLocaleLowerCase())).size !== draft.options.length)
      problems.push('Cần từ 2 đến 12 phương án khác nhau, không để trống và không vượt 4.000 ký tự mỗi phương án.');
    if (!draft.answers.length || draft.answers.length > 12 || new Set(draft.answers).size !== draft.answers.length || draft.answers.some(answer => !draft.options.includes(answer))
      || (draft.type === 'mcq_single' && draft.answers.length !== 1)) problems.push('Chưa chọn đáp án đúng hợp lệ.');
  } else if (draft.answers.length !== 1 || !draft.answers[0]?.trim() || draft.answers[0].length > 12000) problems.push('Cần đáp án mẫu hoặc hướng dẫn trả lời không vượt 12.000 ký tự.');
  return problems;
}

export const normalizeDraftContent = (value: string) => value.normalize('NFKC').trim().replace(/\s+/g, ' ').toLocaleLowerCase();

export type ConfirmedDocumentDuplicate = {
  draftId: string; otherDraftId: string; kind: 'exact' | 'similar'; content: string; otherContent: string;
};

export function confirmedDocumentDuplicates(error: unknown, selection: DocumentDraft[]): ConfirmedDocumentDuplicate[] {
  if (!(error instanceof ApiError) || error.code !== 'DUPLICATE_QUESTIONS') return [];
  const payload = error.details as { error?: { details?: { selected_duplicates?: unknown } } } | undefined;
  const matches = payload?.error?.details?.selected_duplicates;
  if (!Array.isArray(matches)) return [];
  const byId = new Map(selection.map(draft => [draft.id, draft]));
  return matches.flatMap(match => {
    const draft = byId.get(match?.draft_id);
    const other = byId.get(match?.other_draft_id);
    const kind = match?.kind;
    if (!draft || !other || draft.id === other.id || (kind !== 'exact' && kind !== 'similar')) return [];
    return [{ draftId: draft.id, otherDraftId: other.id, kind, content: draft.content, otherContent: other.content }];
  });
}

export function needsSourceReview(draft: DocumentDraft) {
  const check = draft.quality_check;
  return check?.status === 'review' || check?.grounded === false || !!check?.flags.length;
}

export function approvedDraft(draft: DocumentDraft, approvals: Record<string, string>) {
  return !needsSourceReview(draft) || approvals[draft.id] === JSON.stringify(draft);
}

/** Review feedback is optional analytics. Import still validates every selected draft. */
export function documentImportReview(drafts: DocumentDraft[], selectedIds: string[], existingContents: string[], documentImages: DocumentImage[] = [],
  confirmed: ConfirmedDocumentDuplicate[] = [], approvals: Record<string, string> = {}) {
  const selected = new Set(selectedIds);
  const selection = drafts.filter(draft => selected.has(draft.id));
  const existing = new Set(existingContents.map(normalizeDraftContent));
  const normalized = new Map(selection.map(draft => [draft.id, normalizeDraftContent(draft.content)]));
  const contents = new Map(selection.map(draft => [draft.id, draft.content]));
  const confirmedByPair = new Map(confirmed.filter(pair => contents.get(pair.draftId) === pair.content && contents.get(pair.otherDraftId) === pair.otherContent)
    .map(pair => [`${pair.draftId}:${pair.otherDraftId}`, pair.kind]));
  const duplicates = new Map<string, { otherDraftId: string; kind: 'exact' | 'similar' }[]>();
  function addDuplicate(draftId: string, otherDraftId: string, kind: 'exact' | 'similar') {
    const matches = duplicates.get(draftId) ?? [];
    matches.push({ otherDraftId, kind });
    duplicates.set(draftId, matches);
  }
  for (const [index, draft] of selection.entries()) {
    for (const other of selection.slice(index + 1)) {
      const kind = confirmedByPair.get(`${draft.id}:${other.id}`) ?? confirmedByPair.get(`${other.id}:${draft.id}`)
        ?? (normalized.get(draft.id) === normalized.get(other.id) ? 'exact' : nearDuplicateQuestion(draft.content, other.content) ? 'similar' : null);
      if (kind) {
        addDuplicate(draft.id, other.id, kind);
        addDuplicate(other.id, draft.id, kind);
      }
    }
  }
  const imageIds = new Set(documentImages.map(image => image.id));
  const problems = new Map(drafts.map(draft => {
    const issues = draftProblems(draft);
    if (!approvedDraft(draft, approvals)) issues.push('Hãy đối chiếu nguồn và xác nhận riêng câu này trước khi thêm.');
    const content = normalizeDraftContent(draft.content);
    if (existing.has(content)) issues.push('Câu hỏi này có thể đã tồn tại trong ngân hàng. Vui lòng sửa hoặc bỏ chọn câu trùng.');
    else if (existingContents.some(old => nearDuplicateQuestion(draft.content, old))) issues.push('Câu hỏi gần trùng hoặc diễn đạt lại nội dung đã có trong ngân hàng.');
    if (draft.quality_check?.flags.includes('POTENTIAL_DUPLICATE')) issues.push('Câu hỏi có thể trùng nội dung. Vui lòng sửa hoặc bỏ chọn.');
    const images = draft.images ?? [];
    if (images.some(image => !imageIds.has(image.id)) || new Set(images.map(image => image.id)).size !== images.length)
      issues.push('Hình ảnh nguồn chưa khớp với tài liệu. Vui lòng tải lại phiên tài liệu.');
    return [draft.id, issues] as const;
  }));
  const invalidSelection = selection.filter(draft => problems.get(draft.id)!.length > 0 || duplicates.has(draft.id));
  return { selection, problems, duplicates, invalidSelection, readyCount: selection.length - invalidSelection.length };
}

const publicCodes = new Set(['DRAFT_CHANGED', 'UNSUPPORTED_DOCUMENT', 'DOCUMENT_TOO_LARGE', 'DOCUMENT_TOO_LONG', 'ENCRYPTED_DOCUMENT',
  'CORRUPT_DOCUMENT', 'DOCUMENT_HAS_NO_TEXT', 'DOCUMENT_HAS_TOO_LITTLE_TEXT', 'DOCUMENT_PARSE_TIMEOUT', 'DOCUMENT_BUSY', 'DOCUMENT_NOT_FOUND',
  'DOCUMENT_EXPIRED', 'NO_IMPORTABLE_QUESTIONS', 'TOO_MANY_DRAFTS', 'GENERATION_NOT_CONFIGURED',
  'GENERATION_TIMEOUT', 'GENERATION_UNAVAILABLE', 'INVALID_GENERATION', 'UNGROUNDED_GENERATION',
  'DOCUMENT_ALREADY_IMPORTED', 'DUPLICATE_QUESTIONS', 'IMPORT_FAILED', 'DOCUMENT_STORAGE_ERROR', 'INVALID_DRAFT', 'INVALID_BATCH',
  'IMAGE_REQUIRES_VISION', 'UNSUPPORTED_DOCUMENT_IMAGE']);
export function documentError(cause: unknown, fallback: string): string {
  if (cause instanceof ApiError && aiErrorMessage(cause.code)) return aiErrorMessage(cause.code)!;
  if (cause instanceof ApiError && publicCodes.has(cause.code ?? '')) return cause.message;
  if (cause instanceof ApiError && cause.status === 429) return aiErrorMessage('AI_RATE_LIMITED')!;
  if (cause instanceof ApiError && [0, 408, 502, 503, 504].includes(cause.status)) return aiErrorMessage('AI_PROVIDER_UNAVAILABLE')!;
  if (cause instanceof ApiError && cause.status >= 500) return 'Máy chủ gặp lỗi khi tạo bản nháp. Vui lòng thử lại; quản trị viên có thể kiểm tra nhật ký AI.';
  if (cause instanceof SyntaxError) return aiErrorMessage('AI_INVALID_RESPONSE')!;
  if (cause instanceof ApiError && cause.status === 422) return 'Một câu hỏi chưa hợp lệ. Vui lòng kiểm tra nội dung, phương án, đáp án và điểm trước khi thêm.';
  return fallback;
}

const uploadStatusMessages: Record<number, string> = {
  0: 'Không gửi được tệp đến máy chủ. Kiểm tra kết nối rồi thử lại.',
  401: 'Phiên đăng nhập không còn hợp lệ. Vui lòng đăng nhập lại rồi chọn tệp.',
  403: 'Tài khoản hiện tại không có quyền tải tài liệu lên ngân hàng này.',
  404: 'Ngân hàng câu hỏi không còn khả dụng. Hãy mở lại ngân hàng bạn có quyền truy cập.',
  408: 'Tải hoặc đọc tệp quá thời gian chờ. Hãy thử lại hoặc chia nhỏ tệp.',
  413: 'Tệp vượt quá giới hạn tải lên. Hãy chọn tệp tối đa 10 MB.',
  415: 'Định dạng tệp không được hỗ trợ. Hãy chọn tệp PDF hoặc DOCX.',
  422: 'Máy chủ không nhận được tệp hợp lệ. Hãy chọn lại tệp PDF hoặc DOCX.',
};

export function documentUploadError(cause: unknown): string {
  if (cause instanceof ApiError) {
    if (publicCodes.has(cause.code ?? '')) return cause.message;
    const message = uploadStatusMessages[cause.status];
    if (message) return message;
    if (cause.status >= 500) return 'Máy chủ tạm thời không đọc được tệp. Vui lòng thử lại sau.';
  }
  return 'Chưa đọc được tài liệu. Vui lòng thử lại.';
}
