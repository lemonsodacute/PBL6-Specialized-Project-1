// A Quick Tunnel gets its hostname after the Next.js build has completed.
export function apiOrigin(): string {
  if (process.env.NEXT_PUBLIC_OWL_SAME_ORIGIN === '1' && typeof window !== 'undefined') {
    return window.location.origin;
  }
  return process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000';
}
