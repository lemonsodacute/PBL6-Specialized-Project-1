'use client';

import { useEffect, useRef, useState } from 'react';
import { FileText, Paperclip, Square } from 'lucide-react';
import { ApiError, apiFetch, apiUpload } from '@/lib/api';
import type { DocumentScope, DocumentSession } from '@/lib/question-documents';
import { DocumentRange, invalidRange } from '@/components/DocumentRange';
import { Button } from '@/components/ui/Button';
import styles from './SupportChat.module.css';
import ui from './StudyChat.module.css';

type Study = Pick<DocumentSession, 'id' | 'filename' | 'expires_at' | 'file_type' | 'page_count' | 'section_titles' | 'warnings'>;
type Claim = { answer: string; quote: string; page: number | null; section: string; context: string; chunk_id: string };
type Reply = { mode: 'verified' | 'missing' | 'extract'; passage_count: number; claims: Claim[] };
type Turn = { question: string; result: Reply; range: string };

function Citation({ claim, url }: { claim: Claim; url?: string }) {
  const position = claim.context.indexOf(claim.quote);
  return <div className={ui.claim}>
    {claim.answer && <p>{claim.answer}</p>}
    <details>
      <summary><strong>{claim.page ? `Trang ${claim.page}` : `${claim.section} · Đoạn ${claim.chunk_id.replace('chunk-', '')}`}</strong>
        <q>{claim.quote}</q></summary>
      {position >= 0 && <p>{claim.context.slice(0, position)}<mark>{claim.quote}</mark>{claim.context.slice(position + claim.quote.length)}</p>}
    </details>
    {claim.page && url && <a className={ui.open} href={`${url}#page=${claim.page}`} target="_blank" rel="noopener noreferrer">Mở PDF ở trang {claim.page} ↗</a>}
  </div>;
}

export function StudyChat({ sessionId, visible }: { sessionId: string; visible: boolean }) {
  const base = `/support-assistant/sessions/${sessionId}/documents`;
  const [doc, setDoc] = useState<Study>();
  const [scope, setScope] = useState<DocumentScope>({});
  const [turns, setTurns] = useState<Turn[]>([]);
  const [text, setText] = useState('');
  const [pending, setPending] = useState('');
  const [error, setError] = useState('');
  const [url, setUrl] = useState<string>();
  const [expired, setExpired] = useState(false);
  const request = useRef<AbortController | null>(null);
  const last = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const follow = useRef(true);
  const busy = !!pending;
  const bad = !!doc && invalidRange(doc, scope);
  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => {
    if (!doc) return;
    const timeout = window.setTimeout(() => setExpired(true), Math.max(0, Date.parse(doc.expires_at) - Date.now()));
    return () => {
      window.clearTimeout(timeout);
      if (url) URL.revokeObjectURL(url);
      void apiFetch(`${base}/${doc.id}`, { method: 'DELETE' }).catch(() => {});
    };
  }, [base, doc, url]);
  useEffect(() => {
    if (!visible || !last.current || !follow.current) return;
    const target = last.current.lastElementChild as HTMLElement | null;
    if (target) last.current.scrollTop = target.offsetTop;
  }, [turns, visible, pending, error]);
  const run = async (label: string, work: (signal: AbortSignal) => Promise<void>) => {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    follow.current = true;
    setError(''); setPending(label);
    try {
      await work(controller.signal);
    } catch (cause) {
      if (cause instanceof ApiError && ['DOCUMENT_EXPIRED', 'DOCUMENT_NOT_FOUND'].includes(cause.code ?? '')) setExpired(true);
      setError(controller.signal.aborted ? 'Đã dừng. Bạn có thể thử lại.' :
        cause instanceof ApiError ? cause.message : 'Mất kết nối. Hãy thử lại khi có mạng.');
    } finally {
      request.current = null;
      setPending('');
      if (visible) window.requestAnimationFrame(() => box.current?.focus({ preventScroll: true }));
    }
  };
  const attach = (file: File) => {
    if (!/\.(pdf|docx)$/i.test(file.name) || file.size > 10 * 1024 * 1024 || !file.size) {
      setError('Chọn tệp PDF hoặc DOCX có nội dung, tối đa 10 MB.'); return;
    }
    void run('Đang đọc tài liệu…', async signal => {
      const body = new FormData();
      body.append('document', file);
      const book = await apiUpload<Study>(base, body, signal);
      if (signal.aborted) return;
      if (book.file_type === 'pdf') setUrl(URL.createObjectURL(new Blob([file], { type: 'application/pdf' })));
      setDoc(book); setExpired(false);
    });
  };
  const ask = () => {
    const question = text.trim();
    if (!doc || bad || !question || expired) return;
    const range = scope.section_title || (doc.file_type === 'pdf' ? `Trang ${scope.page_from ?? 1}–${scope.page_to ?? doc.page_count}` : 'Toàn bộ tài liệu');
    void run('Đang tìm và đối chiếu đoạn trích…', async signal => {
      const { data } = await apiFetch<{ data: Reply }>(`${base}/${doc.id}/ask`,
        { method: 'POST', body: { question, ...scope }, signal, timeoutMs: 75000 });
      if (signal.aborted) return;
      setTurns(old => [...old, { question, range, result: data }]);
      setText('');
    });
  };
  return <div hidden={!visible} className={ui.panel}>
    <div className={ui.scroll} ref={last} onScroll={e => {
      const el = e.currentTarget;
      follow.current = el.scrollHeight - el.clientHeight - el.scrollTop < 64;
    }}>
      {!doc ? <div className={ui.empty}>
        <FileText size={32} aria-hidden="true" />
        <strong>Hỏi trên một tài liệu</strong>
        <p>Chọn PDF để mở đúng trang hoặc DOCX để xem mục và đoạn trích. Dùng tệp có văn bản đọc được.</p>
        <input hidden type="file" ref={input} accept=".pdf,.docx" onChange={e => {
          const file = e.target.files?.[0]; e.target.value = ''; if (file) attach(file);
        }} />
        <Button disabled={busy} onClick={() => input.current?.click()}><Paperclip size={16} aria-hidden="true" /> Chọn tệp</Button>
        <small>Tối đa 10 MB · PDF tối đa 200 trang</small>
        <small>Văn bản được lưu tạm tối đa 2 giờ. Khi hỏi, câu hỏi và các đoạn liên quan có thể được gửi đến dịch vụ AI. Tránh tài liệu mật. Hội thoại tài liệu chỉ hiển thị đến khi bạn đóng khung chat.</small>
      </div> : <>
        <div className={ui.book}>
          <div className={ui.row}><strong>{doc.filename}</strong><Button size="sm" variant="ghost" disabled={busy} onClick={() => {
            setDoc(undefined); setUrl(undefined); setTurns([]); setScope({}); setError(''); setExpired(false);
          }}>Gỡ tệp</Button></div>
          {doc.warnings.map((w, i) => <p key={i}>{w}</p>)}
          <DocumentRange book={doc} value={scope} onChange={setScope} disabled={busy || expired} />
          {!turns.length && <div className={styles.quickActions}>
            {['Tóm tắt nội dung chính', 'Giải thích các khái niệm chính'].map(q =>
              <button key={q} type="button" disabled={busy} onClick={() => { setText(q); box.current?.focus(); }}>{q}</button>)}
          </div>}
        </div>
        {turns.map(({ question, range, result }, i) => <div className={ui.turn} key={i}>
          <small>{range}</small>
          <p className={styles.bubble}>{question}</p>
          {result.mode === 'missing' && <p>Chưa tìm thấy đoạn trích đủ căn cứ. Thử dùng từ khóa trong tài liệu hoặc mở rộng phạm vi.</p>}
          {result.mode === 'extract' && <p>AI chưa được cấu hình. Đây là các đoạn tìm thấy trong tệp.</p>}
          {result.mode === 'verified' && <small>AI đã tham khảo {result.passage_count} đoạn. Mở trích dẫn để kiểm tra cách diễn giải.</small>}
          {result.claims.map((claim, index) => <Citation key={index} claim={claim} url={url} />)}
        </div>)}
      </>}
      {pending && <p role="status">{pending}</p>}
      {error && <p role="alert">{error}</p>}
      {expired && <p role="alert">Phiên đọc đã hết hạn. Gỡ tệp và chọn lại để tiếp tục.</p>}
    </div>
    {(doc || busy) && <form className={styles.composer} onSubmit={e => { e.preventDefault(); ask(); }}>
      {doc && <small className={ui.row}><span>{doc.filename}</span><button type="button" onClick={() => last.current?.scrollTo({ top: 0 })}>Phạm vi</button></small>}
      <div className={styles.composeRow}>
        {doc && <textarea ref={box} rows={2} maxLength={2000} aria-label="Câu hỏi theo tài liệu" disabled={busy || expired}
          placeholder="Hỏi về nội dung tệp…" value={text} onChange={e => setText(e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); ask(); } }} />}
        {busy ? <Button type="button" variant="outline" onClick={() => request.current?.abort()}><Square size={14} /> Dừng</Button>
          : <Button type="submit" disabled={!text.trim() || bad || expired}>Hỏi</Button>}
      </div>
    </form>}
  </div>;
}
