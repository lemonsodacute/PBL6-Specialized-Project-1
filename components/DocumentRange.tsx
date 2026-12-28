import type { DocumentScope, DocumentSession } from '@/lib/question-documents';
import styles from './DocumentRange.module.css';

type Book = Pick<DocumentSession, 'file_type' | 'section_titles' | 'page_count'>;

export function invalidRange(book: Book, scope: DocumentScope) {
  return [scope.page_from, scope.page_to].some(n => n != null &&
    (!Number.isInteger(n) || n < 1 || n > (book.page_count || 200))) ||
    (scope.page_from ?? 1) > (scope.page_to ?? book.page_count ?? 200);
}

export function DocumentRange({ book, value, onChange, disabled }: {
  book: Book; value: DocumentScope; onChange: (value: DocumentScope) => void; disabled?: boolean;
}) {
  if (book.file_type === 'docx') return (
    <label className={styles.range}>Phạm vi tài liệu
      <select value={value.section_title ?? ''} disabled={disabled}
        onChange={e => onChange(e.target.value ? { section_title: e.target.value } : {})}>
        <option value="">Tất cả các mục</option>
        {book.section_titles?.map(t => <option key={t} value={t}>{t}</option>)}
      </select>
    </label>
  );
  if (book.file_type !== 'pdf') return null;
  const bad = invalidRange(book, value);
  return <div className={styles.range} role="group" aria-label="Phạm vi trang PDF">
    {(['page_from', 'page_to'] as const).map(key => <label key={key}>
      {key === 'page_from' ? 'Từ trang' : 'Đến trang'}
      <input type="number" min={1} max={book.page_count ?? 200} step={1} disabled={disabled} aria-invalid={bad}
        placeholder={key === 'page_from' ? '1' : String(book.page_count ?? '')} value={value[key] ?? ''}
        onChange={e => onChange({ ...value, [key]: e.target.value ? Number(e.target.value) : undefined })} />
    </label>)}
    <button type="button" disabled={disabled || (value.page_from == null && value.page_to == null)} onClick={() => onChange({})}>Tất cả</button>
    {bad && <small role="alert">Hãy chọn khoảng trang hợp lệ từ 1 đến {book.page_count}.</small>}
  </div>;
}
