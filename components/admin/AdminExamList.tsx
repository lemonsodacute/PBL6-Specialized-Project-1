import { ClipboardList } from 'lucide-react';
import { Badge, LoadingSkeleton, Table } from '@/components/ui';
import { CollectionPagination, EmptySearchState } from '@/components/collections/CollectionToolbar';
import type { CollectionState } from '@/lib/collections';
import type { ReactNode } from 'react';
import type { ManagedExam } from '@/components/teacher/ExamEditor';
import { ExamActions, type ExamAction, type ExamAttemptState } from '@/components/teacher/ExamActions';
import { AdminCollection } from './AdminCollection';

const statusLabels: Record<string, string> = { draft: 'Bản nháp', published: 'Đã xuất bản', ongoing: 'Đang diễn ra', closed: 'Đã đóng' };
const date = (value: string) => new Date(value).toLocaleString('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', dateStyle: 'short', timeStyle: 'short' });

export function AdminExamList({ state, items, total, loading, error, toolbar, attempts, actorId, onAction }: {
  state: CollectionState; items: ManagedExam[]; total: number | null; loading: boolean; error: string; toolbar: ReactNode;
  attempts: Record<string, ExamAttemptState> | null; actorId?: string; onAction: (exam: ManagedExam, action: ExamAction) => void;
}) {
  return <AdminCollection title="Danh sách đề thi" description="Quản lý đề thi, lớp được giao và các yêu cầu lưu trữ." kind="exams" toolbar={toolbar}
    count={!loading && !error ? `${total ?? items.length} đề thi` : undefined}
    pagination={!error && <CollectionPagination state={state} total={total} count={items.length} loading={loading} />}>
    {loading ? <LoadingSkeleton rows={5} /> : !error && (items.length ? <Table label="Danh sách đề thi"><thead><tr><th>Đề thi</th><th>Lớp được giao</th><th>Thời gian</th><th>Số câu</th><th>Trạng thái</th><th>Thao tác</th></tr></thead><tbody>{items.map(item => <tr key={item.id}>
      <td><div className="admin-record"><span className="admin-record-avatar" aria-hidden="true"><ClipboardList size={20} /></span><div><strong className="admin-record-title">{item.title}</strong><small className="table-description">{item.duration_minutes} phút · {item.require_camera || item.require_mic ? [item.require_camera && 'Camera', item.require_mic && 'Microphone'].filter(Boolean).join(', ') : 'Không yêu cầu thiết bị'}</small></div></div></td>
      <td>{item.classes?.length ? <><span>{item.classes[0].name}</span>{item.classes.length > 1 && <details><summary className="table-description">+{item.classes.length - 1} lớp</summary><ul>{item.classes.slice(1).map(cls => <li key={cls.id}>{cls.name}</li>)}</ul></details>}</> : <span className="table-description">Chưa giao lớp</span>}</td>
      <td><time dateTime={item.start_time}>{date(item.start_time)}</time><small className="table-description">đến <time dateTime={item.end_time}>{date(item.end_time)}</time></small></td>
      <td>{item.questions_count}</td><td><Badge tone={item.status === 'ongoing' ? 'success' : item.status === 'published' ? 'info' : 'neutral'}>{statusLabels[item.status] ?? item.status}</Badge>{item.deletion_request?.status === 'PENDING' && <small className="table-description">Chờ duyệt xóa</small>}</td>
      <td><div className="admin-exam-actions"><ExamActions compact exam={item} attempts={attempts?.[item.id]} role="admin" actorId={actorId} onAction={action => onAction(item, action)} /></div></td>
    </tr>)}</tbody></Table> : <div className="admin-list-empty"><EmptySearchState state={state} /></div>)}
  </AdminCollection>;
}
