'use client';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '@/lib/api';
import type { ClassroomChat, ClassroomTransport } from '@/lib/classroom';
import { friendlyError } from '@/lib/uiErrors';

export function useClassroomChat(id: string, engine?: ClassroomTransport) {
  const [messages, setMessages] = useState<ClassroomChat[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [hasOlder, setHasOlder] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const generation = useRef(0);
  const olderLock = useRef(false);
  const merge = useCallback((incoming: ClassroomChat[]) => setMessages(previous => {
    const rows = new Map(previous.map(row => [row.id, row]));
    for (const row of incoming) rows.set(row.id, row);
    return [...rows.values()].sort((a, b) => a.sequence - b.sequence);
  }), []);

  useEffect(() => {
    let active = true, running = false, cursor: number | undefined;
    const current = ++generation.current;
    setMessages([]); setLoaded(false); setHasOlder(false); setError('');
    const receive = () => { if (active) merge(engine?.messages() || []); };
    const unsubscribe = engine?.subscribe(receive);
    receive();
    const sync = async () => {
      if (running || !active) return;
      running = true;
      try {
        let more = true;
        while (more && active) {
          const { data } = await api.liveClasses.chatHistory(id, cursor === undefined ? {} : { after: cursor });
          if (!active) return;
          const initial = cursor === undefined;
          merge(data.items);
          if (initial) setHasOlder(data.has_more);
          cursor = data.items.at(-1)?.sequence ?? cursor ?? 0;
          more = !initial && data.has_more;
        }
        if (active) { setLoaded(true); setError(''); }
      } catch (cause) {
        if (active) setError(friendlyError(cause, 'Chưa tải được lịch sử trò chuyện.'));
      } finally { running = false; }
    };
    void sync();
    const timer = window.setInterval(() => void sync(), 5000);
    return () => { active = false; if (generation.current === current) generation.current++; unsubscribe?.(); clearInterval(timer); };
  }, [id, engine, merge, retry]);

  const older = async () => {
    if (olderLock.current || !messages.length) return;
    const current = generation.current;
    olderLock.current = true; setLoadingOlder(true);
    try {
      const { data } = await api.liveClasses.chatHistory(id, { before: messages[0].sequence });
      if (generation.current !== current) return;
      merge(data.items); setHasOlder(data.has_more); setError('');
    } catch (cause) { if (generation.current === current) setError(friendlyError(cause, 'Chưa tải được tin nhắn cũ.')); }
    finally { olderLock.current = false; setLoadingOlder(false); }
  };
  return { messages, loaded, hasOlder, loadingOlder, error, older, merge, retry: () => setRetry(value => value + 1) };
}
