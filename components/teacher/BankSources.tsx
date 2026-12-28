'use client';
import { useEffect, useRef, useState } from 'react';
import { apiFetch } from '@/lib/api';
import { Button, Input, Modal } from '@/components/ui';

type Origin = { id: string; content: string; source: {
  filename: string; file_sha256?: string; source_pages: number[]; source_section?: string; source_chunk_id: string;
  excerpt?: string; review?: { at: string };
} };

export function BankSources({ bankId }: { bankId: string }) {
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<Origin[]>([]);
  const [error, setError] = useState(false);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [local, setLocal] = useState<{ digest: string; url: string }>();
  const [notice, setNotice] = useState('');
  const request = useRef(0);
  useEffect(() => () => { if (local) URL.revokeObjectURL(local.url); }, [local]);
  async function chooseFile(file: File) {
    const version = ++request.current;
    setLocal(undefined); setNotice('');
    if (file.size > 10 * 1024 * 1024 || !file.name.toLowerCase().endsWith('.pdf')) {
      setNotice('Hãy chọn đúng tệp PDF đã dùng để nhập câu hỏi.'); return;
    }
    try {
      const hash = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
      if (version !== request.current) return;
      const digest = Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('');
      if (!rows.some(row => row.source.file_sha256 === digest && row.source.source_pages.length)) {
        setNotice('Tệp không khớp với bản PDF đã nhập. Hãy chọn lại bản gốc.'); return;
      }
      setLocal({ digest, url: URL.createObjectURL(new Blob([file], { type: 'application/pdf' })) });
      setNotice('Đã khớp bản PDF gốc. Mở câu hỏi để đi tới trang trích dẫn.');
    } catch { setNotice('Không thể kiểm tra bản gốc trên trình duyệt này.'); }
  }
  const load = async () => {
    setOpen(true); setLoading(true); setError(false); setRows([]); setSearch('');
    try {
      const response = await apiFetch<{ data: Origin[] }>(`/question-banks/${bankId}/question-sources`);
      setRows(response.data);
    } catch { setError(true); }
    finally { setLoading(false); }
  };
  const matches = rows.filter(({ content, source }) =>
    [content, source.filename, source.source_section, source.excerpt].join(' ').toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
  return <>
    <Button variant="outline" disabled={loading} onClick={() => void load()}>Tra cứu nguồn</Button>
    <Modal open={open} title="Nguồn câu hỏi khi nhập" onClose={() => { request.current++; setLocal(undefined); setNotice(''); setOpen(false); setRows([]); }}>
      {loading ? <p role="status">Đang tải nguồn…</p> : error ?
        <p role="alert">Chưa tải được dữ liệu. <Button variant="outline" onClick={() => void load()}>Thử lại</Button></p>
        : !rows.length ? <p>Chưa có câu hỏi kèm nguồn đã lưu trong ngân hàng này.</p> :
          <div className="document-fields">
            <Input aria-label="Tìm câu hỏi hoặc tên tệp" placeholder="Tìm câu hỏi, tệp hoặc đoạn trích…" value={search} onChange={e => setSearch(e.target.value)} />
            <small role="status">{matches.length} / {rows.length} câu có nguồn. Nếu câu đã được sửa, hãy kiểm tra lại bản gốc.</small>
            {rows.some(row => row.source.file_sha256 && row.source.source_pages.length) && <label>
              Chọn lại PDF gốc để mở trang trên máy, không tải lên máy chủ
              <input type="file" accept=".pdf" onChange={e => {
                const file = e.target.files?.[0]; e.target.value = ''; if (file) void chooseFile(file);
              }} />
            </label>}
            {notice && <small role="status">{notice}</small>}
            {matches.map(({ id, content, source }) => <details key={id} className="document-source" style={{ overflowWrap: 'anywhere' }}>
              <summary>{content}</summary>
              <p><strong>{source.filename}</strong> · {source.source_pages.length ?
                `Trang ${source.source_pages.join(', ')}` : source.source_section || source.source_chunk_id}</p>
              {local && local.digest === source.file_sha256 && <div className="document-controls">
                {source.source_pages.map(page => <a key={page} href={`${local.url}#page=${page}`} target="_blank" rel="noopener noreferrer">Mở trang {page} ↗</a>)}
              </div>}
              {source.excerpt ? <blockquote>{source.excerpt}</blockquote> : <small>Chỉ lưu vị trí nguồn.</small>}
              {source.review && <p>Đã duyệt riêng lúc {new Date(source.review.at).toLocaleString('vi-VN')}</p>}
            </details>)}
          </div>}
    </Modal>
  </>;
}
