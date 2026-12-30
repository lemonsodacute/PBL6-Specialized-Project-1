import { api, getSessionToken } from './api';
import { listQuery, type ListParams } from './collection-query';

const sorts = {
  '/student/classes': 'newest',
  '/student/live-classes': 'active',
  '/student/exams': 'newest',
  '/student/history': 'started',
  '/student/grades': 'submitted',
};
type Destination = keyof typeof sorts;

function fetchList(path: Destination, params: ListParams) {
  switch (path) {
    case '/student/classes': return api.classes.list(params);
    case '/student/live-classes': return api.liveClasses.list(params);
    case '/student/exams':
      return api.exams.list({ ...params, actionable_only: true, include_completed: true,
        period: undefined, page: undefined, limit: undefined, sort: 'newest' });
    default: {
      const history = path === '/student/history';
      return api.attempts.mine({ ...params, summary_only: true, completed_only: !history,
        time_field: history ? 'started' : 'submitted',
        from_time: params.from_time ? new Date(String(params.from_time)+'T00:00:00+07:00').toISOString() : undefined,
        to_time: params.to_time ? new Date(String(params.to_time)+'T23:59:59.999+07:00').toISOString() : undefined });
    }
  }
}

// Hand off one request from a real Next.js navigation to its destination.
// No hover requests, persistent cache, or reuse on subsequent visits.
let pending: { path: Destination; token: string; query: string; response: Promise<unknown> } | undefined;

export function startStudentList(href: string) {
  pending = undefined;
  if (!Object.prototype.hasOwnProperty.call(sorts, href)) return;
  const token = getSessionToken();
  if (!token) return;
  const path = href as Destination;
  const params = { page: 1, limit: 20, sort: sorts[path] };
  const response = fetchList(path, params);
  const entry = { path, token, query: listQuery(params), response };
  pending = entry;
  const release = () => { if (pending === entry) pending = undefined; };
  void response.catch(release);
  window.setTimeout(release, 2000);
}

export function readStudentList(path: Destination, params: ListParams) {
  const entry = pending;
  if (entry?.path === path) {
    pending = undefined;
    if (entry.token === getSessionToken() && entry.query === listQuery(params)) return entry.response;
  }
  return fetchList(path, params);
}
