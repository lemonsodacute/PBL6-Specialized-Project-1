import { apiOrigin } from './api-origin';
import { listQuery, type ListParams } from './collection-query';
import { isCompletedAttempt } from './studentExamStatus';
/** Typed-ish API boundary for the FastAPI service described in IMPLEMENTATION_SPEC.md. */
import type { EntryIdentityResult, IdentityResult, IdentityStatus } from './identity';
import type { UserProfile } from './profile';
import type { CardStatus } from './student-card';
import { parseCardPreview } from './student-card';
import { readPersonalSettings } from './settings';
import type { ProfileRequest, ProfileRequestStatus } from './profile-requests';
import type { DocumentCapabilities, DocumentConfiguration, DocumentDraft, DocumentSession, RegenerateDraftOptions } from './question-documents';
const API_URL = apiOrigin().replace(/\/$/, '');
const API_PREFIX = `${API_URL}/api/v1`;
export async function downloadAPIFile(path:string,filename:string) {
  const token=getSessionToken();
  const response=await fetchWithSession(API_PREFIX+path,{credentials:'include',cache:'no-store',headers:token?{Authorization:`Bearer ${token}`}:{}});
  if(!response.ok) throw new ApiError('Download failed',response.status);
  if(!response.headers.get('content-type')?.startsWith('text/csv'))throw new Error('Invalid export response');
  const blob=await response.blob();const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;link.download=filename;document.body.appendChild(link);link.click();link.remove();window.setTimeout(()=>URL.revokeObjectURL(url),1000);
}

export async function fetchProtectedImage(path: string, signal: AbortSignal): Promise<Blob> {
  if (!path.startsWith('/question-images/') && !/^\/question-banks\/[^/]+\/documents\/[^/]+\/images\//.test(path))
    throw new Error('Invalid protected image');
  const token = getSessionToken();
  const response = await fetchWithSession(`${API_PREFIX}${path}`, { signal, credentials: 'include', cache: 'no-store',
    headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!response.ok || !response.headers.get('content-type')?.startsWith('image/png')) throw new Error('Image unavailable');
  return response.blob();
}

/**
 * Quan ly access token trong sessionStorage (moi tab doc lap).
 *
 * Ly do dung sessionStorage thay localStorage:
 * - sessionStorage tach biet theo tab: tab A va tab B co sessionStorage rieng
 *   nen dang nhap tai khoan khac o tab B khong ghi de token cua tab A.
 * - localStorage dung chung toan trinh duyet theo origin: tab sau dang nhap
 *   ghi de token tab truoc lam tab truoc goi API bi 401 roi bi dang xuat.
 *
 * @security sessionStorage de bi XSS doc trom hon cookie httpOnly.
 * Cookie httpOnly van duoc gui song song (credentials: 'include') de ho tro
 * luong 1-tab thong thuong va lam lop bao ve du phong khi khong co token.
 * Truoc khi deploy production hay danh gia muc do rui ro XSS cua ung dung.
 */
const SESSION_TOKEN_KEY = 'ai-proctoring-access-token';

export function getSessionToken(): string | null {
  if (typeof window === 'undefined') return null;
  return window.sessionStorage.getItem(SESSION_TOKEN_KEY);
}

export function setSessionToken(token: string): void {
  if (typeof window === 'undefined') return;
  window.sessionStorage.setItem(SESSION_TOKEN_KEY, token);
}

export function clearSessionToken(): void {
  if (typeof window === 'undefined') return;
  window.sessionStorage.removeItem(SESSION_TOKEN_KEY);
}

export class ApiError extends Error {
  status: number;
  code?: string;
  details?: unknown;
  constructor(message: string, status: number, code?: string, details?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export const SESSION_USER_KEY = 'ai-proctoring-current-user';

function tabUserId(): string | undefined {
  try {
    return JSON.parse(window.sessionStorage.getItem(SESSION_USER_KEY) || 'null')?.id;
  } catch { return undefined; }
}

// Read only scheduling and account-binding hints. The server verifies credentials.
function tokenHints(token: string | null): { exp?: number; ver?: number; sub?: string } {
  try {
    const payload = token?.split('.')[1];
    if (payload) return JSON.parse(atob(payload.replace(/-/g, '+').replace(/_/g, '/'))) ?? {};
  } catch { /* A missing hint leaves recovery to the first 401. */ }
  return {};
}

type Renewal = { user: { id: string }; access_token: string };
let pending: { userId: string; token: string | null; promise: Promise<Renewal> } | undefined;

function renewSession(): Promise<Renewal> {
  const userId = tabUserId();
  const token = getSessionToken();
  const hints = tokenHints(token);
  if (!userId || (hints.sub && hints.sub !== userId)) {
    return Promise.reject(new ApiError('Phiên đăng nhập không khớp.', 401, 'SESSION_ACCOUNT_MISMATCH'));
  }
  if (pending && pending.userId === userId && pending.token === token) return pending.promise;
  // Never send a stale access credential to the refresh endpoint. Its
  // HttpOnly cookie must match this tab, including after a password reset.
  const promise = apiFetch<Renewal>('/auth/refresh', {
    method: 'POST', body: { user_id: userId, session_version: hints.ver }, timeoutMs: 12_000,
  }).then(result => {
    if (!result?.access_token || result.user?.id !== userId || tabUserId() !== userId || getSessionToken() !== token) {
      throw new ApiError('Phiên đăng nhập đã thay đổi.', 401, 'SESSION_ACCOUNT_MISMATCH');
    }
    setSessionToken(result.access_token);
    return result;
  }).finally(() => {
    if (pending?.promise === promise) pending = undefined;
  });
  pending = { userId, token, promise };
  return promise;
}

export function watchSession(userId: string) {
  let retryAfter = 0;
  const check = () => {
    if (document.visibilityState === 'hidden' || tabUserId() !== userId || Date.now() < retryAfter) return;
    const { exp } = tokenHints(getSessionToken());
    if (typeof exp !== 'number' || exp * 1000 - Date.now() > 5 * 60_000) return;
    retryAfter = Date.now() + 30_000;
    void renewSession().catch((error) => {
      if (error instanceof ApiError && error.status === 401) retryAfter = Date.now() + 5 * 60_000;
    });
  };
  const resume = () => { retryAfter = 0; check(); };
  const interval = window.setInterval(check, 30_000);
  document.addEventListener('visibilitychange', check);
  window.addEventListener('online', resume);
  window.addEventListener('pageshow', check);
  check();
  return () => {
    window.clearInterval(interval);
    document.removeEventListener('visibilitychange', check);
    window.removeEventListener('online', resume);
    window.removeEventListener('pageshow', check);
  };
}

// Only retry a rejected authenticated request once. Never replay after an
// ambiguous network failure, an account change, logout or cancellation.
export async function fetchWithSession(url: string, init: RequestInit): Promise<Response> {
  const userId = tabUserId();
  const token = getSessionToken();
  const response = await fetch(url, init);
  if (response.status !== 401 || !userId || !token || init.signal?.aborted || tabUserId() !== userId) return response;
  const headers = new Headers(init.headers);
  if (headers.get('authorization') !== 'Bearer ' + token || !getSessionToken()) return response;
  if (getSessionToken() === token) await renewSession();
  const fresh = getSessionToken();
  if (!fresh || userId !== tabUserId() || init.signal?.aborted) return response;
  headers.set('Authorization', 'Bearer ' + fresh);
  return fetch(url, { ...init, headers });
}

function validationMessage(payload: unknown): string | undefined {
  if (!payload || typeof payload !== 'object') return undefined;
  const error = 'error' in payload ? (payload as { error?: unknown }).error : undefined;
  if (!error || typeof error !== 'object' || !('details' in error) || !Array.isArray((error as { details?: unknown }).details)) return undefined;
  const details = (error as { details: unknown[] }).details;
  const messages = details.map((item) => {
    if (!item || typeof item !== 'object') return '';
    const row = item as { loc?: unknown[]; msg?: unknown };
    const location = Array.isArray(row.loc) ? row.loc.filter(Boolean).join('.') : '';
    return location && row.msg ? `${location}: ${String(row.msg)}` : row.msg ? String(row.msg) : '';
  }).filter(Boolean);
  return messages.length ? messages.join('; ') : undefined;
}

type RequestOptions = Omit<RequestInit, 'body'> & { body?: unknown; timeoutMs?: number };

export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (options.signal?.aborted) abort();
  else options.signal?.addEventListener('abort', abort, { once: true });
  // Tang timeout mac dinh len 30s; backend dev co the xu ly WebSocket nang song song.
  const timeout = window.setTimeout(() => controller.abort(), options.timeoutMs ?? 30_000);
  const headers = new Headers(options.headers);
  headers.set('Accept', 'application/json');
  if (options.body !== undefined) headers.set('Content-Type', 'application/json');

  // Uu tien Bearer token tu sessionStorage (per-tab) thay vi phu thuoc cookie chung.
  // Cookie van duoc gui qua credentials:'include' lam lop du phong cho 1-tab thuong.
  const sessionToken = getSessionToken();
  if (path !== '/auth/refresh' && sessionToken && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${sessionToken}`);
  }

  try {
    const send = path.startsWith('/auth/') && path !== '/auth/me' ? fetch : fetchWithSession;
    const response = await send(`${API_PREFIX}${path}`, {
      ...options,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      credentials: 'include',
      headers,
      signal: controller.signal,
    });
    const contentType = response.headers.get('content-type') ?? '';
    const payload = contentType.includes('json') ? await response.json() : await response.text();
    if (process.env.NODE_ENV === 'development' && path.includes('/submit')) console.debug('[API submit]', { status: response.status });
    if (!response.ok) {
      const nestedError = typeof payload === 'object' && payload && 'error' in payload ? (payload as { error?: unknown }).error : undefined;
      const message = validationMessage(payload) ?? (typeof nestedError === 'object' && nestedError && 'message' in nestedError ? String(nestedError.message) : typeof payload === 'object' && payload && 'message' in payload ? String(payload.message) : `API request failed (${response.status})`);
      const code = typeof nestedError === 'object' && nestedError && 'code' in nestedError ? String(nestedError.code) : typeof payload === 'object' && payload && 'error_code' in payload ? String(payload.error_code) : undefined;
      throw new ApiError(message, response.status, code, payload);
    }
    return payload as T;
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      // A timeout is an expected recoverable state, not a Next.js dev overlay error.
      if (process.env.NODE_ENV === 'development') {
        console.warn('[API timeout]', { endpoint: path.split('?')[0], timeoutMs: options.timeoutMs ?? 30_000 });
      }
      throw new ApiError('API phản hồi quá chậm. Kiểm tra Backend và thử lại.', 408, 'API_TIMEOUT');
    }
    if (error instanceof TypeError) {
      // Browsers throw TypeError for connection refused, DNS, blocked mixed content
      // and CORS. Never console.error here: Next.js treats that as an uncaught
      // development overlay even though the page already handles the error.
      if (process.env.NODE_ENV === 'development') {
        console.warn('[API unavailable]', {
          endpoint: path.split('?')[0],
          apiOrigin: API_URL,
          reason: error.message,
        });
      }
      throw new ApiError(
        'Không kết nối được Backend. Kiểm tra API tại ' + API_URL +
        '/api/v1/health, NEXT_PUBLIC_API_URL và CORS; sau đó thử lại.',
        0, 'NETWORK_ERROR',
      );
    }
    throw error;
  } finally {
    options.signal?.removeEventListener('abort', abort);
    window.clearTimeout(timeout);
  }
}

export async function apiUpload<T>(path: string, form: FormData, signal?: AbortSignal): Promise<T> {
  const headers = new Headers({ Accept: 'application/json' });
  const sessionToken = getSessionToken();
  if (sessionToken) headers.set('Authorization', `Bearer ${sessionToken}`);
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (signal?.aborted) abort();
  else signal?.addEventListener('abort', abort, { once: true });
  const timeout = window.setTimeout(() => controller.abort(), 60_000);
  try {
  const response = await fetchWithSession(`${API_PREFIX}${path}`, { method: 'POST', credentials: 'include', headers, body: form, signal: controller.signal });
  const contentType = response.headers.get('content-type') ?? '';
  const payload = contentType.includes('json') ? await response.json() : await response.text();
  if (!response.ok) {
    const error = typeof payload === 'object' && payload && 'error' in payload ? payload.error : payload;
    const message = validationMessage(payload) ?? (error && typeof error === 'object' && 'message' in error ? String(error.message) : `API request failed (${response.status})`);
    const code = error && typeof error === 'object' && 'code' in error ? String(error.code) : undefined;
    throw new ApiError(message, response.status, code, payload);
  }
  if (typeof payload === 'object' && payload && 'data' in payload) return (payload as { data: T }).data;
  return payload as T;
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw new ApiError('Yêu cầu quá thời gian chờ. Vui lòng kiểm tra kết nối và thử lại.', 408);
    if (error instanceof TypeError) throw new ApiError('Không thể kết nối đến máy chủ. Vui lòng kiểm tra mạng và thử lại.', 0);
    throw error;
  } finally {
    signal?.removeEventListener('abort', abort);
    window.clearTimeout(timeout);
  }
}

export const api = {
  settings: {
    me: async () => readPersonalSettings((await apiFetch<{ data: import('./settings').PersonalSettings }>('/settings/me', { cache: 'no-store' })).data),
    updateMe: async (body: import('./settings').PersonalSettingsPatch) => readPersonalSettings((await apiFetch<{ data: import('./settings').PersonalSettings }>('/settings/me', { method: 'PATCH', body })).data),
    system: async () => (await apiFetch<{ data: import('./settings').SystemSettings }>('/admin/settings', { cache: 'no-store' })).data,
    updateSystem: async (body: Partial<import('./settings').SystemSettings>) => (await apiFetch<{ data: import('./settings').SystemSettings }>('/admin/settings', { method: 'PATCH', body })).data,
    support: async () => (await apiFetch<{ data: { support_text: string } }>('/settings/support', { cache: 'no-store' })).data,
  },
  teacherResults: {
    report: async (examId: string, params:ListParams={}) => (await apiFetch<{ data: import('./teacher-results').TeacherReport }>(`/exams/${encodeURIComponent(examId)}/report${listQuery(params)?'?'+listQuery(params):''}`, { cache: 'no-store' })).data,
    attempt: async (attemptId: string) => (await apiFetch<{ data: import('./teacher-results').TeacherAttemptResult }>(`/attempts/${encodeURIComponent(attemptId)}/result`, { cache: 'no-store' })).data,
  },
  teacherReports: {
    overview: async (examId = '',params:ListParams={}) => (await apiFetch<{ data: import('./teacher-reports').ReportsOverview }>(`/teacher/reports${listQuery({...params,exam_id:examId||undefined})?'?'+listQuery({...params,exam_id:examId||undefined}):''}`, { cache: 'no-store' })).data,
    attempt: async (attemptId: string,params:ListParams={}) => (await apiFetch<{ data: import('./teacher-reports').AttemptReport }>(`/reports/attempts/${encodeURIComponent(attemptId)}${listQuery(params)?'?'+listQuery(params):''}`, { cache: 'no-store' })).data,
    exportCSV: (examId='',params:ListParams={}) => downloadAPIFile('/teacher/reports?'+listQuery({...params,exam_id:examId||undefined,format:'csv',page:undefined,limit:undefined}),`bao-cao-${examId||'tat-ca'}.csv`),
  },
  profileRequests: {
    status: async () => (await apiFetch<{ data: ProfileRequestStatus }>('/identity/profile-verification/status', { cache: 'no-store' })).data,
    send: async () => (await apiFetch<{ data: ProfileRequestStatus }>('/identity/profile-verification/request', { method: 'POST', body: {} })).data,
    list: (page: number, studentId?: string) => apiFetch<{ data: ProfileRequest[]; meta: { total: number } }>(`/users/profile-verification/requests?page=${page}&limit=20${studentId ? `&student_id=${encodeURIComponent(studentId)}` : ''}`, { cache: 'no-store' }),
    reject: (id: string, version: number, reason: string) => apiFetch(`/users/profile-verification/requests/${id}/reject`, { method: 'POST', body: { identity_profile_version: version, rejection_reason: reason } }),
  },
  studentCard: {
    status: async () => (await apiFetch<{ data: CardStatus }>('/identity/student-card/status', { cache: 'no-store' })).data,
    preview: async (image: File) => { const form = new FormData(); form.append('image', image); return parseCardPreview(await apiUpload<unknown>('/identity/student-card/preview', form)); },
    confirm: async (preview_id: string) => (await apiFetch<{ data: CardStatus }>('/identity/student-card/confirm', { method: 'POST', body: { preview_id }, timeoutMs: 60_000 })).data,
    image: async (path: string, signal: AbortSignal) => {
      if (!/^\/api\/v1\/identity\/student-card\/previews\/[0-9a-f-]+\/(card|face)$/.test(path)) throw new Error('Đường dẫn ảnh không hợp lệ.');
      const token = getSessionToken();
      const response = await fetchWithSession(`${API_URL}${path}`, { signal, cache: 'no-store', credentials: 'include', headers: token ? { Authorization: `Bearer ${token}` } : {} });
      if (!response.ok) throw new Error('Ảnh xem trước không còn khả dụng. Vui lòng tải lại ảnh thẻ.');
      return response.blob();
    },
  },
  auth: {
    updatePhone: (phone: string | null) => apiFetch<{ user: UserProfile }>('/auth/me', { method: 'PATCH', body: { phone } }),
    updateProfile: (profile: { full_name: string; phone: string | null }) => apiFetch<{ user: UserProfile }>('/auth/me', { method: 'PATCH', body: profile }),
    updateAvatar: (avatar: File, profile: { full_name: string; phone: string | null }) => {
      const form = new FormData(); form.append('avatar', avatar); form.append('profile', JSON.stringify(profile));
      return apiUpload<{ user: UserProfile }>('/auth/me/avatar', form);
    },
    // login va register tra them access_token trong body de frontend luu vao sessionStorage.
    login: (email: string, password: string) => apiFetch<{ user: unknown; access_token: string }>('/auth/login', { method: 'POST', body: { email, password } }),
    register: (full_name: string, email: string, password: string) => apiFetch<{ user: unknown; access_token: string }>('/auth/register', { method: 'POST', body: { full_name, email, password } }),
    forgotPassword: (email: string) => apiFetch<{ message: string; reset_token?: string }>('/auth/forgot-password', { method: 'POST', body: { email } }),
    resetPassword: (token: string, password: string) => apiFetch<{ message: string }>('/auth/reset-password', { method: 'POST', body: { token, password } }),
    refresh: renewSession,
    logout: () => apiFetch<void>('/auth/logout', { method: 'POST' }),
    me: () => apiFetch<{ user: UserProfile }>('/auth/me'),
  },
  users: {
    get: (id: string) => apiFetch<{ data: unknown }>(`/users/${encodeURIComponent(id)}`, { cache: 'no-store' }),
    list: (params: ListParams = {}) => apiFetch<{ data: unknown[]; total: number; page: number; limit: number }>('/users?' + new URLSearchParams(Object.entries(params).filter(([, value]) => value !== undefined && value !== '').map(([key, value]) => [key, String(value)]))),
    create: (body: unknown) => apiFetch<unknown>('/users', { method: 'POST', body }),
    update: (id: string, body: unknown) => apiFetch<unknown>(`/users/${id}`, { method: 'PUT', body }),
    resetPassword: (id: string, password: string) => apiFetch<unknown>(`/users/${id}/reset-password`, { method: 'POST', body: { password } }),
    remove: (id: string) => apiFetch<unknown>('/users/' + encodeURIComponent(id) + '/account', { method: 'DELETE' }),
    deactivate: (id: string) => apiFetch<unknown>(`/users/${id}`, { method: 'DELETE' }),
    verifyIdentityProfile: (id: string, version: number) => apiFetch<unknown>(`/users/${id}/identity-profile/verify`, { method: 'POST', body: { identity_profile_version: version } }),
  },
  exams: {
    sebCapabilities: () => apiFetch<{data: {enabled: boolean; origin: string}}>('/exams/seb/capabilities').then(response => response.data),
    list: (params: ListParams = {}) => apiFetch<unknown[]>('/exams?' + new URLSearchParams(Object.entries(params).filter(([, value]) => value !== undefined && value !== '').map(([key, value]) => [key, String(value)]))),
    get: (id: string) => apiFetch<unknown>(`/exams/${id}`),
    create: (body: unknown) => apiFetch<unknown>('/exams', { method: 'POST', body }),
    update: (id: string, body: unknown) => apiFetch<unknown>(`/exams/${id}`, { method: 'PATCH', body }),
    delete: (id: string) => apiFetch<void>(`/exams/${id}`, { method: 'DELETE' }),
    requestDeletion: (id: string, reason: string) => apiFetch<{ data: { status: string } }>(`/exams/${id}/deletion-request`, { method: 'POST', body: { reason } }),
    cancelDeletion: (id: string) => apiFetch<{ data: { status: string } }>(`/exams/${id}/deletion-request`, { method: 'DELETE' }),
    reviewDeletion: (id: string, approve: boolean, note = '') => apiFetch<{ data: { status: string; deleted: boolean } }>(`/exams/${id}/deletion-request/review`, { method: 'POST', body: { approve, note } }),
    addQuestion: (id: string, body: unknown) => apiFetch<unknown>(`/exams/${id}/questions`, { method: 'POST', body }),
    replaceQuestions: (id: string, question_ids: string[]) => apiFetch<unknown>(`/exams/${id}/questions`, { method: 'PUT', body: { question_ids } }),
    addRandomQuestions: (id: string, body: unknown) => apiFetch<unknown>(`/exams/${id}/questions/random`, { method: 'POST', body }),
    report: (id: string) => apiFetch<unknown>(`/exams/${id}/report`),
    exportReport: (id: string, format: 'csv' | 'xlsx' = 'xlsx') => apiFetch<unknown>(`/exams/${id}/report/export?format=${format}`, { method: 'POST' }),
    // Backend chưa có endpoint duplicate riêng; UI nhân bản bằng get/create và copy dữ liệu liên quan.
  },
  dashboard: {
    stats: () => apiFetch<unknown>('/dashboard/stats'),
  },
  auditLogs: {
    list: (params: ListParams = {}) => apiFetch<unknown>('/audit-logs?' + new URLSearchParams(Object.entries(params).filter(([, value]) => value !== undefined && value !== '').map(([key, value]) => [key, String(value)]))),
  },
  questionBanks: {
    documentCapabilities: async (id: string) => (await apiFetch<{ data: DocumentCapabilities }>(`/question-banks/${id}/document-capabilities`, { cache: 'no-store' })).data,
    uploadDocument: (id: string, document: File) => { const form = new FormData(); form.append('document', document); return apiUpload<DocumentSession>(`/question-banks/${id}/documents`, form); },
    document: async (id: string, documentId: string) => (await apiFetch<{ data: DocumentSession }>(`/question-banks/${id}/documents/${documentId}`, { cache: 'no-store' })).data,
    discardDocument: (id: string, documentId: string) => apiFetch(`/question-banks/${id}/documents/${documentId}`, { method: 'DELETE' }),
    prepareDocumentDrafts: async (id: string, documentId: string, body: DocumentConfiguration) => (await apiFetch<{ data: DocumentSession }>(`/question-banks/${id}/documents/${documentId}/drafts`, { method: 'POST', body })).data,
    generateDocumentBatch: async (id: string, documentId: string, batch: number) => (await apiFetch<{ data: DocumentSession }>(`/question-banks/${id}/documents/${documentId}/batches/${batch}`, { method: 'POST', body: {}, timeoutMs: 195_000 })).data,
    checkDocumentQuality: async (id: string, documentId: string, questions: DocumentDraft[]) => (await apiFetch<{ data: DocumentSession }>(`/question-banks/${id}/documents/${documentId}/quality`, { method: 'POST', body: { questions }, timeoutMs: 195_000 })).data,
    regenerateDocumentDraft: async (id: string, documentId: string, draftId: string, options?: RegenerateDraftOptions) => (await apiFetch<{ data: DocumentDraft }>(`/question-banks/${id}/documents/${documentId}/drafts/${draftId}/regenerate`, { method: 'POST', body: options ?? {}, timeoutMs: 195_000 })).data,
    importDocumentDrafts: async (id: string, documentId: string, questions: DocumentDraft[], keepExcerpts = false) => (await apiFetch<{ data: { imported_count: number; question_ids: string[] } }>(`/question-banks/${id}/documents/${documentId}/import`, { method: 'POST', body: { questions, keep_excerpts: keepExcerpts }, timeoutMs: 60_000 })).data,
    list: (params: ListParams={}) => apiFetch<unknown>(`/question-banks${listQuery(params)?'?'+listQuery(params):''}`),
    get: (id: string, params:ListParams={}) => apiFetch<unknown>(`/question-banks/${id}${listQuery(params)?'?'+listQuery(params):''}`),
    create: (body: unknown) => apiFetch<unknown>('/question-banks', { method: 'POST', body }),
    update: (id: string, body: unknown) => apiFetch<unknown>(`/question-banks/${id}`, { method: 'PATCH', body }),
    delete: (id: string) => apiFetch<void>(`/question-banks/${id}`, { method: 'DELETE' }),
    questions: (id: string, params: ListParams = {}) => apiFetch<unknown[]>(`/question-banks/${id}/questions?` + new URLSearchParams(Object.entries(params).filter(([, value]) => value !== undefined && value !== '').map(([key, value]) => [key, String(value)]))),
    randomSelect: (id: string, body: unknown) => apiFetch<unknown>(`/question-banks/${id}/random-select`, { method: 'POST', body }),
    createQuestion: (id: string, body: unknown) => apiFetch<unknown>(`/question-banks/${id}/questions`, { method: 'POST', body }),
    updateQuestion: (id: string, body: unknown) => apiFetch<unknown>(`/question-banks/questions/${id}`, { method: 'PATCH', body }),
    deleteQuestion: (id: string) => apiFetch<void>(`/question-banks/questions/${id}`, { method: 'DELETE' }),
  },
  classes: {
    list: (params:ListParams={}) => apiFetch<unknown>(`/classes${listQuery(params)?'?'+listQuery(params):''}`),
    get: (id: string, params:ListParams={}) => apiFetch<unknown>(`/classes/${id}${listQuery(params)?'?'+listQuery(params):''}`),
    create: (body: unknown) => apiFetch<unknown>('/classes', { method: 'POST', body }),
    update: (id: string, body: unknown) => apiFetch<unknown>(`/classes/${id}`, { method: 'PATCH', body }),
    delete: (id: string) => apiFetch<void>(`/classes/${id}`, { method: 'DELETE' }),
    enrollments: (id: string, params:ListParams={}) => apiFetch<unknown[]>(`/classes/${id}/enrollments${listQuery(params)?'?'+listQuery(params):''}`),
    availableStudents: (id: string,params:ListParams={}) => apiFetch<unknown>(`/classes/${id}/enrollments/available${listQuery(params)?'?'+listQuery(params):''}`),
    enroll: (id: string, body: unknown) => apiFetch<unknown>(`/classes/${id}/enrollments`, { method: 'POST', body }),
    unenroll: (id: string, studentId: string) => apiFetch<void>(`/classes/${id}/enrollments/${studentId}`, { method: 'DELETE' }),
  },
  liveClasses: {
    recordings: (id: string) => apiFetch<{ data: import('./class-recordings').RecordingList }>(`/live-classes/${id}/recordings`),
    startRecording: (id: string) => apiFetch<{ data: import('./class-recordings').ClassRecording }>(`/live-classes/${id}/recording/start`, { method: 'POST' }),
    stopRecording: (id: string) => apiFetch<{ data: import('./class-recordings').ClassRecording | null }>(`/live-classes/${id}/recording/stop`, { method: 'POST' }),
    admission: (id: string) => apiFetch<{ data: { status: string } }>(`/live-classes/${id}/admission`, { method: 'POST' }),
    cancelAdmission: (id: string) => apiFetch<unknown>(`/live-classes/${id}/admission`, { method: 'DELETE', keepalive: true }),
    policy: (id: string, body: Partial<import('./classroom').ClassroomPolicy>) => apiFetch<{ data: import('./classroom').ClassroomSession }>(`/live-classes/${id}/policy`, { method: 'POST', body }),
    action: (id: string, action: string, participant_id?: string) => apiFetch<{ data: import('./classroom').ClassroomSession }>(`/live-classes/${id}/actions`, { method: 'POST', body: { action, participant_id } }),
    hand: (id: string, raised: boolean) => apiFetch<unknown>(`/live-classes/${id}/hand`, { method: 'POST', body: { raised } }),
    chat: (id: string, text: string, client_id?: string) => apiFetch<{ data: import('./classroom').ClassroomChat }>(`/live-classes/${id}/chat`, { method: 'POST', body: { text, client_id } }),
    chatHistory: (id: string, cursor: { before?: number; after?: number } = {}) => apiFetch<{ data: import('./classroom').ClassroomChatPage }>(`/live-classes/${id}/chat?${new URLSearchParams(Object.entries(cursor).map(([key, value]) => [key, String(value)]))}`, { cache: 'no-store' }),
    chatFile: (id: string, file: File, text: string, clientId: string) => {
      const form = new FormData(); form.append('file', file); form.append('text', text); form.append('client_id', clientId);
      return apiUpload<import('./classroom').ClassroomChat>(`/live-classes/${id}/chat/files`, form);
    },
    downloadChatFile: async (id: string, messageId: string, filename: string) => {
      const token = getSessionToken();
      const response = await fetchWithSession(`${API_PREFIX}/live-classes/${encodeURIComponent(id)}/chat/${encodeURIComponent(messageId)}/file`, {
        credentials: 'include', cache: 'no-store', headers: token ? { Authorization: `Bearer ${token}` } : {}, signal: AbortSignal.timeout(60_000),
      });
      if (!response.ok) {
        const payload = await response.json().catch(() => null);
        throw new ApiError(payload?.error?.message || 'Không tải được tài liệu.', response.status, payload?.error?.code);
      }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a'); link.href = url; link.download = filename;
      document.body.appendChild(link); link.click(); link.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    },
    list: (params:ListParams={}) => apiFetch<unknown>(`/live-classes${listQuery(params)?'?'+listQuery(params):''}`),
    get: (id: string) => apiFetch<unknown>(`/live-classes/${id}`),
    create: (body: unknown) => apiFetch<unknown>('/live-classes', { method: 'POST', body }),
    start: (id: string) => apiFetch<unknown>(`/live-classes/${id}/start`, { method: 'POST' }),
    end: (id: string) => apiFetch<unknown>(`/live-classes/${id}/end`, { method: 'POST' }),
    token: (id: string) => apiFetch<{ data: import('./classroom').RoomToken }>(`/live-classes/${id}/token`, { method: 'POST' }),
    join: (id: string, sid: string) => apiFetch<unknown>(`/live-classes/${id}/join`, { method: 'POST', body: { participant_sid: sid } }),
    leave: (id: string, sid: string) => apiFetch<unknown>(`/live-classes/${id}/leave`, { method: 'POST', body: { participant_sid: sid }, keepalive: true }),
    attendance: (id: string) => apiFetch<{ data: import('./classroom').AttendanceRow[] }>(`/live-classes/${id}/attendance`),
  },
  recordings: {
    get: (id: string) => apiFetch<{ data: import('./class-recordings').RecordingDetail }>(`/recordings/${id}`),
    playback: async (id: string) => {
      const result = await apiFetch<{ data: { media_path: string; expires_at: string } }>(`/recordings/${id}/playback`);
      if (!result.data.media_path.startsWith(`/recordings/${id}/media?`)) throw new Error('Invalid playback reference');
      return { url: API_PREFIX + result.data.media_path, expires_at: result.data.expires_at };
    },
    publish: (id: string) => apiFetch<{ data: import('./class-recordings').ClassRecording }>(`/recordings/${id}/publish`, { method: 'POST' }),
    unpublish: (id: string) => apiFetch<{ data: import('./class-recordings').ClassRecording }>(`/recordings/${id}/unpublish`, { method: 'POST' }),
    delete: (id: string) => apiFetch<{ data: { deleted: boolean; cleanup_pending: boolean } }>(`/recordings/${id}`, { method: 'DELETE' }),
  },
  examAssignments: {
    list: (params: ListParams & {examId?:string;classId?:string}={}) => apiFetch<unknown>('/exam-assignments?'+listQuery({...params,exam_id:params.examId,class_id:params.classId,examId:undefined,classId:undefined})),
    create: (examId: string, body: unknown) => apiFetch<unknown>('/exam-assignments?exam_id=' + encodeURIComponent(examId), { method: 'POST', body }),
    delete: (id: string) => apiFetch<void>(`/exam-assignments/${id}`, { method: 'DELETE' }),
  },
  attempts: {
    start: (examId: string, entryVerificationId?: string, resumeAttemptId?: string) => apiFetch<unknown>('/attempts', { method: 'POST', body: { exam_id: examId, entry_verification_id: entryVerificationId, resume_attempt_id: resumeAttemptId } }),
    // Backend endpoint for the current student's attempts; used to avoid one request per exam.
    mine: (params: ListParams & {examId?:string} = {}) => apiFetch<unknown>(`/attempts/mine?${listQuery({...params,exam_id:params.examId??params.exam_id,examId:undefined})}`),
    list: (examId: string, params: ListParams = {}) => apiFetch<unknown[]>(`/attempts?exam_id=${encodeURIComponent(examId)}&` + listQuery(params)),
    get: (attemptId: string) => apiFetch<unknown>(`/attempts/${attemptId}`),
    result: (attemptId: string) => apiFetch<unknown>(`/attempts/${attemptId}/result`),
    questions: (attemptId: string) => apiFetch<unknown[]>(`/attempts/${attemptId}/questions`),
    saveAnswer: (attemptId: string, body: unknown) => apiFetch<unknown>(`/attempts/${attemptId}/answers`, { method: 'PUT', body }),
    submit: async (attemptId: string) => {
      const response=await apiFetch<unknown>(`/attempts/${attemptId}/submit`,{method:'POST'});
      const row=response&&typeof response==='object'&&'data' in response?response.data:response;
      if(row&&typeof row==='object'&&'status' in row&&isCompletedAttempt(String(row.status))&&'exam_id' in row&&typeof row.exam_id==='string'){
        window.dispatchEvent(new CustomEvent('student-exam-updated',{detail:{examId:row.exam_id,attemptId,
          studentId:'student_id' in row&&typeof row.student_id==='string'?row.student_id:undefined}}));
      }
      return response;
    },
    timeline: (attemptId: string) => apiFetch<unknown[]>(`/attempts/${attemptId}/timeline`),
    gradeAnswer: (answerId: string, body: unknown) => apiFetch<unknown>(`/answers/${answerId}/grade`, { method: 'PATCH', body }),
    violations: (attemptId: string, body: unknown) => apiFetch<unknown>(`/attempts/${attemptId}/violations`, { method: 'POST', body }),
    startProctoring: (attemptId: string, body: unknown = {}) => apiFetch<unknown>(`/proctoring/sessions/${attemptId}`, { method: 'POST', body }),
    uploadRecording: async (attemptId: string, recording: Blob) => {
      const form = new FormData(); form.append('recording', recording, `${attemptId}.webm`);
      const uploadHeaders = new Headers({ Accept: 'application/json' });
      const sessionToken = getSessionToken();
      if (sessionToken) uploadHeaders.set('Authorization', `Bearer ${sessionToken}`);
      const response = await fetchWithSession(`${API_PREFIX}/proctoring/sessions/${attemptId}/recording`, { method: 'POST', credentials: 'include', headers: uploadHeaders, body: form });
      const payload = await response.json();
      if (!response.ok) throw new ApiError(payload?.error?.message ?? 'Không lưu được video giám sát.', response.status, payload?.error?.code);
      return payload;
    },
    detectionEvent: (body: unknown) => apiFetch<unknown>('/proctoring/detection-events', { method: 'POST', body }),
  },
  identity: {
    verifyEntry: (examId: string, image: Blob, consent: boolean, extra: Blob[] = []) => {
      const form = new FormData();
      form.append('image', image, 'entry-verification.jpg');
      extra.forEach(frame => form.append('extra', frame, 'live.jpg'));
      form.append('consent', String(consent));
      form.append('prepare_gaze', 'true');
      return apiUpload<EntryIdentityResult>(`/identity/exams/${examId}/verify-entry`, form);
    },
    sampleEntryGaze: (proofId: string, image: Blob) => {
      const form = new FormData();
      form.append('frame', image, 'neutral.jpg');
      return apiUpload<unknown>(`/proctoring/entry/${proofId}/gaze/frame`, form);
    },
    status: async () => (await apiFetch<{ data: IdentityStatus }>('/identity/status')).data,
    enroll: (images: Blob[], consent: boolean) => { const form = new FormData(); images.forEach((image, index) => form.append(['front', 'left', 'right'][index], image, `identity-${index}.jpg`)); form.append('consent', String(consent)); return apiUpload<IdentityStatus>('/identity/enroll', form); },
    delete: () => apiFetch<void>('/identity', { method: 'DELETE' }),
    check: (image: Blob, consent: boolean) => { const form = new FormData(); form.append('image', image, 'check.jpg'); form.append('consent', String(consent)); return apiUpload<IdentityResult>('/identity/check', form); },
    verify: (examId: string, image: Blob, consent: boolean, extra: Blob[] = []) => {
      const form = new FormData();
      form.append('image', image, 'verification.jpg');
      extra.forEach(frame => form.append('extra', frame, 'live.jpg'));
      form.append('consent', String(consent));
      return apiUpload<IdentityResult>(`/identity/exams/${examId}/verify`, form);
    },
    examStatus: async (examId: string) => (await apiFetch<{ data: { verified: boolean; status: string } }>(`/identity/exams/${examId}/status`)).data,
  },

};

export function getMonitorWebSocketUrl(examId: string) {
  const url = new URL(`${API_PREFIX}/ws/monitor/${examId}`);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  return url.toString();
}
