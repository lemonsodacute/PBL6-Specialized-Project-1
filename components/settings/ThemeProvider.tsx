'use client';
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { useAuth } from '@/components/auth/AuthContext';
import { api } from '@/lib/api';
import type { ThemePreference } from '@/lib/settings';

type ResolvedTheme = 'light' | 'dark';
const ThemeContext = createContext<{
  preference: ThemePreference;
  resolved: ResolvedTheme;
  saving: boolean;
  saveTheme: (theme: ThemePreference) => Promise<ThemePreference>;
} | null>(null);
const valid = (theme: unknown): theme is ThemePreference => ['light', 'dark', 'system'].includes(String(theme));
const cacheKey = (id: string) => `ai-proctoring-theme:${id}`;
function apply(theme: ThemePreference): ResolvedTheme {
  const resolved = theme === 'system' ? window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light' : theme;
  const root = document.documentElement;
  const previous = root.dataset.theme;
  if (previous && previous !== resolved) {
    root.classList.add('theme-switching');
    root.dataset.theme = resolved;
    root.style.colorScheme = resolved;
    void root.offsetHeight;
    window.requestAnimationFrame(() => root.classList.remove('theme-switching'));
  } else {
    root.dataset.theme = resolved;
    root.style.colorScheme = resolved;
  }
  return resolved;
}
export function ThemeProvider({ children }: { children: ReactNode }) {
  const { user, authReady } = useAuth();
  const [preference, setPreference] = useState<ThemePreference>('system');
  const [resolved, setResolved] = useState<ResolvedTheme>('light');
  const [saving, setSaving] = useState(false);
  const pending = useRef<string>();
  const currentUser = useRef(user?.id); currentUser.current = user?.id;
  const revision = useRef(0);
  const savedTheme = useCallback((theme: ThemePreference) => {
    if (!valid(theme) || currentUser.current !== user?.id) return;
    revision.current++;
    setPreference(theme); setResolved(apply(theme));
    if (user?.id) { try { localStorage.setItem(cacheKey(user.id), theme); } catch { /* The server save is authoritative even when storage is unavailable. */ } }
  }, [user?.id]);
  async function saveTheme(theme: ThemePreference) {
    const id = user?.id;
    if (!id || pending.current === id) throw new Error('Không thể lưu giao diện lúc này.');
    pending.current = id;
    setSaving(true);
    try {
      const settings = await api.settings.updateMe({ theme });
      savedTheme(settings.theme);
      return settings.theme;
    } finally {
      if (pending.current === id) {
        pending.current = undefined;
        setSaving(false);
      }
    }
  }
  useEffect(() => {
    if (!authReady) return;
    let active = true; const id = user?.id;
    const request = ++revision.current;
    let cached: ThemePreference = 'system';
    if (id) { try { const value = localStorage.getItem(cacheKey(id)); if (valid(value)) cached = value; } catch { /* Storage is optional. */ } }
    setPreference(cached); setResolved(apply(cached));
    if (id) void api.settings.me().then(settings => { if (active && currentUser.current === id && request === revision.current) savedTheme(settings.theme); }).catch(() => undefined);
    return () => { active = false; };
  }, [authReady, user?.id, savedTheme]);
  useEffect(() => {
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const update = () => { if (preference === 'system') setResolved(apply('system')); };
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, [preference]);
  return <ThemeContext.Provider value={{ preference, resolved, saving, saveTheme }}>{children}</ThemeContext.Provider>;
}
export function useTheme() {
  const context = useContext(ThemeContext);
  if (!context) throw new Error('useTheme requires ThemeProvider');
  return context;
}

