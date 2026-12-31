import type { ObjectCorrection } from './proctoring';
import { apiFetch } from './api';
import type { QuestionImage } from '@/types';
export type ListResponse<T> = { data: T[]; meta: { total: number; page: number; limit: number; topics?: string[] } };
export type NotebookQuestion = { question_id: string; attempt_id: string; exam_title: string; content: string; type: string; topic: string | null; options_json: unknown; images?: QuestionImage[] | null; student_answer?: unknown; correct_answer?: unknown; explanation?: string; note: string; mastered: boolean };
export type Practice = { id: string; created_at: string; submitted_at: string | null; correct_count: number | null; total: number; questions: NotebookQuestion[]; responses: { question_id: string; selected: string[]; is_correct: boolean }[] | null };
export type Review = { id: string; kind: 'GRADE' | 'PROCTOR'; attempt_id: string; question_id: string | null; event_id: string | null; reason: string; status: 'PENDING' | 'ACCEPTED' | 'REJECTED'; response: string | null; previous_points: string | null; revised_points: string | null; current_points: string | number | null; max_points: string | number | null; reviewed_at: string | null; created_at: string; exam_id: string; exam_title: string; student_name: string; student_code: string | null; reviewer_name: string | null; target_label: string; event_version: number | null; event_status: string | null; object_event_type?: string | null };
export type LearningAlert = { attempt_number?: number; occurrence_count?: number; id: string; attempt_id: string; exam_title: string; message: string; event_type: string; occurred_at: string; status: string; review_note: string | null; request_id: string | null };
export const reviewLabels = { PENDING: 'Chờ xem xét', ACCEPTED: 'Đã chấp nhận', REJECTED: 'Không chấp nhận' };
export const learningDate = (value: string) => new Date(value).toLocaleString('vi-VN');
export const learningApi = {
  notebook: (page: number, topic: string) => apiFetch<ListResponse<NotebookQuestion>>(`/learning/notebook?page=${page}&topic=${encodeURIComponent(topic)}`),
  note: (q: NotebookQuestion, note: string, mastered: boolean) => apiFetch(`/learning/notebook/${q.question_id}`, { method: 'PUT', body: { attempt_id: q.attempt_id, note, mastered } }),
  start: (topic: string, count: number) => apiFetch<{ data: Practice }>('/learning/practice', { method: 'POST', body: { topic: topic || null, count } }),
  practice: (id: string) => apiFetch<{ data: Practice }>(`/learning/practice/${id}`),
  history: () => apiFetch<{ data: Omit<Practice, 'questions' | 'responses'>[] }>('/learning/practice'),
  submit: (id: string, answers: Record<string, string[]>) => apiFetch<{ data: Practice }>(`/learning/practice/${id}/submit`, { method: 'POST', body: { answers: Object.entries(answers).map(([question_id, selected]) => ({ question_id, selected })) } }),
  reviews: (params: URLSearchParams) => apiFetch<ListResponse<Review>>(`/learning/reviews?${params}`),
  request: (body: { kind: 'GRADE' | 'PROCTOR'; attempt_id: string; question_id?: string; event_id?: string; reason: string }) => apiFetch<{ data: Review }>('/learning/reviews', { method: 'POST', body }),
  decision: (review: Review, status: 'ACCEPTED' | 'REJECTED', response: string, points: string, correction?: ObjectCorrection) => apiFetch<{ data: Review }>(`/learning/reviews/${review.id}/decision`, { method: 'POST', body: { status, response, correction, points: review.kind === 'GRADE' && status === 'ACCEPTED' ? Number(points) : null, expected_points: review.current_points, expected_event_version: review.event_version } }),
  alerts: (page: number, attempt?: string) => apiFetch<ListResponse<LearningAlert>>(`/learning/alerts?page=${page}${attempt ? `&attempt_id=${encodeURIComponent(attempt)}` : ''}`),
};
