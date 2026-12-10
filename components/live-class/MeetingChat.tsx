'use client';
import { useEffect, useRef, useState } from 'react';
import { Download, FileText, MessageSquare, Paperclip, Send, X } from 'lucide-react';
import { api } from '@/lib/api';
import { friendlyError } from '@/lib/uiErrors';
import type { useClassroomChat } from './useClassroomChat';
import styles from './MeetingChat.module.css';

const extensions = ['pdf', 'docx', 'xlsx', 'pptx', 'txt', 'csv', 'png', 'jpg', 'jpeg'];
const fileSize = (size: number) => size >= 1024 * 1024 ? `${(size / (1024 * 1024)).toFixed(1)} MB` : `${Math.max(1, Math.ceil(size / 1024))} KB`;
type Props = { id: string; chat: ReturnType<typeof useClassroomChat>; userId?: string; canChat: boolean; connected: boolean; readOnly?: boolean };

export function MeetingChat({ id, chat, userId, canChat, connected, readOnly = false }: Props) {
  const [text, setText] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [downloading, setDownloading] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const log = useRef<HTMLDivElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const bottom = useRef(true);
  const sendLock = useRef(false);
  const draftId = useRef('');
  const downloadLock = useRef(false);
  const latest = chat.messages.at(-1)?.sequence;
  const disabled = sending || !canChat || !connected || readOnly;

  useEffect(() => { if (bottom.current) end.current?.scrollIntoView({ block: 'nearest' }); }, [latest]);
  const changed = () => { draftId.current = ''; setError(''); };
  const selectFile = (selected?: File) => {
    if (!selected) return;
    if (!extensions.includes(selected.name.split('.').at(-1)?.toLowerCase() || '')) { setError('Định dạng chưa hỗ trợ. Chọn PDF, DOCX, XLSX, PPTX, TXT, CSV, PNG hoặc JPG.'); return; }
    if (!selected.size || selected.size > 10 * 1024 * 1024) { setError('Chọn file có nội dung, dung lượng tối đa 10 MB.'); return; }
    if (selected.name.length > 180) { setError('Tên file tối đa 180 ký tự. Hãy đổi tên file rồi thử lại.'); return; }
    changed(); setFile(selected);
  };
  const send = async () => {
    if (sendLock.current || disabled || (!text.trim() && !file)) return;
    sendLock.current = true; setSending(true); setError('');
    draftId.current ||= crypto.randomUUID();
    try {
      const message = file
        ? await api.liveClasses.chatFile(id, file, text.trim(), draftId.current)
        : (await api.liveClasses.chat(id, text.trim(), draftId.current)).data;
      bottom.current = true; chat.merge([message]); setText(''); setFile(null); draftId.current = '';
    } catch (cause) { setError(friendlyError(cause, 'Chưa gửi được. Nội dung đã được giữ lại để bạn thử lại.')); }
    finally { sendLock.current = false; setSending(false); }
  };
  const download = async (messageId: string, filename: string) => {
    if (downloadLock.current) return;
    downloadLock.current = true; setDownloading(messageId); setError('');
    try { await api.liveClasses.downloadChatFile(id, messageId, filename); }
    catch (cause) { setError(friendlyError(cause, 'Chưa tải được tài liệu.')); }
    finally { downloadLock.current = false; setDownloading(null); }
  };
  const loadOlder = async () => {
    const element = log.current;
    const height = element?.scrollHeight || 0;
    bottom.current = false;
    await chat.older();
    requestAnimationFrame(() => { if (element) element.scrollTop += element.scrollHeight - height; });
  };
  return <section className={styles.chat} aria-label="Trò chuyện và tài liệu">
    <div className={styles.intro}><MessageSquare size={16} aria-hidden="true"/><span>Tin nhắn và tài liệu được lưu theo buổi học.</span></div>
    {chat.error && <div className={styles.error} role="alert">{chat.error}<button type="button" onClick={chat.retry}>Thử lại</button></div>}
    <div ref={log} className={styles.log} role="log" aria-label="Tin nhắn phòng học" aria-relevant="additions" onScroll={() => { const element = log.current; if (element) bottom.current = element.scrollHeight - element.scrollTop - element.clientHeight < 80; }}>
      {chat.hasOlder && <button type="button" className={styles.older} disabled={chat.loadingOlder} onClick={() => void loadOlder()}>{chat.loadingOlder ? 'Đang tải…' : 'Xem tin nhắn cũ'}</button>}
      {!chat.loaded && !chat.error && <p role="status">Đang tải trò chuyện…</p>}
      {chat.loaded && !chat.messages.length && <div className={styles.empty}><MessageSquare size={28} aria-hidden="true"/><strong>Bắt đầu cuộc trò chuyện</strong><p>Gửi lời nhắn hoặc chia sẻ tài liệu với cả lớp.</p></div>}
      {chat.messages.map(message => <article key={message.id} className={`${styles.message} ${message.sender === userId ? styles.own : ''}`} data-message-id={message.id}>
        <div className={styles.meta}><strong>{message.sender === userId ? `${message.name} (Bạn)` : message.name}</strong><time dateTime={new Date(message.time).toISOString()}>{new Date(message.time).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' })}</time></div>
        {message.text && <p>{message.text}</p>}
        {message.file && <button type="button" className={styles.attachment} disabled={downloading !== null} onClick={() => void download(message.id, message.file!.name)} aria-label={`Tải ${message.file.name}`}><FileText size={23} aria-hidden="true"/><span><strong>{message.file.name}</strong><small>{downloading === message.id ? 'Đang tải…' : fileSize(message.file.size)}</small></span><Download size={18} aria-hidden="true"/></button>}
      </article>)}
      <div ref={end}/>
    </div>
    {error && <p className={styles.error} role="alert">{error}</p>}
    {readOnly ? <p className={styles.notice}>Buổi học đã kết thúc. Bạn vẫn có thể xem tin nhắn và tải tài liệu.</p> : <>
      {!canChat && <p className={styles.notice}>Giảng viên đã tắt trò chuyện và gửi tài liệu.</p>}
      {!connected && <p className={styles.notice}>Đang chờ kết nối để gửi tin nhắn.</p>}
      <form className={styles.composer} onSubmit={event => { event.preventDefault(); void send(); }}>
        {file && <div className={styles.selectedFile}><FileText size={20} aria-hidden="true"/><span><strong>{file.name}</strong><small>{fileSize(file.size)}</small></span><button type="button" disabled={sending} aria-label="Bỏ tài liệu đã chọn" onClick={() => { changed(); setFile(null); }}><X size={18}/></button></div>}
        <label className={styles.label} htmlFor={`classroom-chat-${id}`}>Tin nhắn cho cả lớp</label>
        <textarea id={`classroom-chat-${id}`} aria-label="Tin nhắn" placeholder="Nhắn tin cho lớp…" rows={2} maxLength={1000} value={text} disabled={disabled} onChange={event => { changed(); setText(event.target.value); }} onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); void send(); } }}/>
        <div className={styles.actions}>
          <input ref={input} type="file" className={styles.fileInput} aria-label="Chọn tài liệu" accept={extensions.map(extension => `.${extension}`).join(',')} disabled={disabled} onChange={event => { selectFile(event.target.files?.[0]); event.target.value = ''; }}/>
          <button type="button" className={styles.attachButton} disabled={disabled} onClick={() => input.current?.click()}><Paperclip size={18} aria-hidden="true"/>Đính kèm</button>
          <button type="submit" className={styles.sendButton} disabled={disabled || (!text.trim() && !file)}><Send size={17} aria-hidden="true"/>{sending ? 'Đang gửi…' : 'Gửi'}</button>
        </div>
        <p className={styles.hint} role="status">{sending ? 'Đang gửi nội dung đến lớp…' : 'Tối đa 10 MB/file · Enter gửi, Shift+Enter xuống dòng'}</p>
      </form>
    </>}
  </section>;
}
