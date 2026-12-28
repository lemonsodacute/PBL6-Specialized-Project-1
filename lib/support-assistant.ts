import { apiOrigin } from './api-origin';
import { ApiError, apiFetch, getSessionToken } from './api';
import type { AIError } from './ai-provider';
import type { SupportCase } from './support-chat';

const API_URL = apiOrigin().replace(/\/$/, '');
const API_PREFIX = `${API_URL}/api/v1`;

export type SupportSource = { id: string; title: string; route: string; steps: string[];
  kind?: 'system_data'; choices?: { label: string; value: string }[];
  links?: { label: string; route: string }[] };
export type AssistantSession = {
  id: string; status: SupportCase['status']; phase: 'CATEGORY' | 'DETAIL' | 'FEEDBACK' | 'ESCALATE' | 'UNAVAILABLE' | 'DATA' | 'CHAT';
  provider_configured: boolean;
  provider_error?: AIError | null;
  ai_error?: AIError | null;
  support_error?: { code: 'SUPPORT_KNOWLEDGE_NOT_FOUND'; message: string } | null;
  category: string | null; conversation_id: string | null; greeting: string;
  title?: string; topic?: string | null; created_at?: string; updated_at?: string;
  closed_at?: string | null; closed_by?: string | null;
  categories: { id: string; label: string }[]; topics: { id: string; label: string }[];
  suggestions?: string[];
  messages: { id: string; user_text: string; assistant_text: string; sources: SupportSource[]; used_provider: boolean; created_at: string; action?: string }[];
};
export type SupportHistoryItem = { id: string; status: AssistantSession['status']; title: string; created_at: string; updated_at: string; closed_at: string | null; unread_count?: number };
export type SupportCommand = { client_id: string; action: 'category' | 'topic' | 'message' | 'clarify' | 'retry' | 'resolved' | 'unresolved' | 'escalate' | 'close' | 'reopen'; text?: string; value?: string; route?: string };

async function actStream(
  id: string,
  command: SupportCommand,
  options?: { onDelta?: (text: string) => void; signal?: AbortSignal },
): Promise<{ data: AssistantSession }> {
  if (command.action !== 'message' || typeof ReadableStream === 'undefined') {
    return apiFetch<{ data: AssistantSession }>(`/support-assistant/sessions/${encodeURIComponent(id)}/turns`, {
      method: 'POST', body: command, timeoutMs: 75_000,
    });
  }
  const controller = new AbortController();
  const onAbort = () => controller.abort();
  if (options?.signal?.aborted) onAbort();
  else options?.signal?.addEventListener('abort', onAbort, { once: true });
  const timeout = window.setTimeout(() => controller.abort(), 75_000);
  const headers = new Headers({
    Accept: 'text/event-stream, application/json',
    'Content-Type': 'application/json',
  });
  const token = getSessionToken();
  if (token) headers.set('Authorization', `Bearer ${token}`);
  try {
    const response = await fetch(`${API_PREFIX}/support-assistant/sessions/${encodeURIComponent(id)}/turns`, {
      method: 'POST', credentials: 'include', headers, body: JSON.stringify(command), signal: controller.signal,
    });
    const contentType = response.headers.get('content-type') ?? '';
    if (!response.ok) {
      const payload = contentType.includes('json') ? await response.json().catch(() => null) : null;
      const err = payload && typeof payload === 'object' && 'error' in payload ? (payload as { error?: { code?: string; message?: string } }).error : null;
      throw new ApiError(err?.message ?? `API request failed (${response.status})`, response.status, err?.code, payload);
    }
    if (!contentType.includes('text/event-stream') || !response.body) {
      return (await response.json()) as { data: AssistantSession };
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let finalSession: AssistantSession | null = null;
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, '\n');
      let boundary = buffer.indexOf('\n\n');
      while (boundary !== -1) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        let eventName = 'message';
        const dataLines: string[] = [];
        for (const line of frame.split('\n')) {
          if (line.startsWith('event:')) eventName = line.slice(6).trim();
          else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
        }
        const rawData = dataLines.join('\n');
        if (rawData) {
          try {
            const parsed = JSON.parse(rawData) as { text?: string; data?: AssistantSession; error?: { code?: string; message?: string } };
            if (eventName === 'delta' && parsed.text) options?.onDelta?.(parsed.text);
            else if (eventName === 'done' && parsed.data) finalSession = parsed.data;
            else if (eventName === 'error' && parsed.error) {
              throw new ApiError(parsed.error.message ?? 'Không xử lý được yêu cầu.', 403, parsed.error.code);
            }
          } catch (cause) {
            if (cause instanceof ApiError) throw cause;
          }
        }
        boundary = buffer.indexOf('\n\n');
      }
    }
    if (finalSession) return { data: finalSession };
    throw new ApiError('Phản hồi bị gián đoạn. Hãy thử lại để tải kết quả.', 502, 'STREAM_INCOMPLETE');
  } catch (error) {
    if (controller.signal.aborted || (error instanceof DOMException && error.name === 'AbortError')) {
      if (!options?.signal?.aborted) throw new ApiError('Trợ lý phản hồi quá lâu. Hãy thử lại.', 504, 'AI_TIMEOUT');
      throw new ApiError('Đã dừng tạo phản hồi.', 499, 'STREAM_ABORTED');
    }
    throw error;
  } finally {
    window.clearTimeout(timeout);
    options?.signal?.removeEventListener('abort', onAbort);
  }
}

export const supportAssistant = {
  start: (fresh = false, client_id?: string) => apiFetch<{ data: AssistantSession }>('/support-assistant/sessions', { method: 'POST', body: { new: fresh, ...(client_id ? { client_id } : {}) } }),
  history: (cursor?: string) => apiFetch<{ data: SupportHistoryItem[]; meta: { next_cursor: string | null } }>(`/support-assistant/sessions${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''}`),
  get: (id: string) => apiFetch<{ data: AssistantSession }>(`/support-assistant/sessions/${encodeURIComponent(id)}`),
  act: (id: string, command: SupportCommand) => apiFetch<{ data: AssistantSession }>(`/support-assistant/sessions/${encodeURIComponent(id)}/turns`, { method: 'POST', body: command, timeoutMs: 75_000 }),
  actStream,
};
