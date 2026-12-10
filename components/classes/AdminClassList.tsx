import Link from 'next/link';
import { ArrowUpRight, BookOpen, CalendarDays, FileText, GraduationCap, Plus, Users } from 'lucide-react';
import { ActionMenu, Button, Card, LoadingSkeleton, Table } from '@/components/ui';
import { CollectionPagination, CollectionToolbar, EmptySearchState, commonSorts } from '@/components/collections/CollectionToolbar';
import type { ClassCollectionListProps } from './ClassCollectionList';
import type { ClassRow } from './ClassCollection';
import styles from './AdminClassList.module.css';

function initials(name: string) {
  return name.trim().split(/\s+/).slice(-2).map(part => part[0]).join('').toLocaleUpperCase('vi-VN');
}

export function AdminClassList({ state, rows, total, loading, error, onRetry, onDelete }: ClassCollectionListProps & { onDelete: (item: ClassRow) => void }) {
  const available = !loading && !error;
  const format = (value: number) => value.toLocaleString('vi-VN');
  const metrics = [
    { label: 'Lớp học phù hợp', value: total, icon: BookOpen, tone: 'teal' },
    { label: 'Lượt sinh viên trên trang', value: rows.reduce((sum, item) => sum + item.students_count, 0), icon: Users, tone: 'blue' },
    { label: 'Đề thi được giao trên trang', value: rows.reduce((sum, item) => sum + item.exams_count, 0), icon: FileText, tone: 'violet' },
  ];

  return <div className={`workspace-page ${styles.page}`}>
    <header className={`page-context ${styles.header}`}>
      <div><span className={styles.eyebrow}><GraduationCap size={16} aria-hidden="true" /> QUẢN LÝ ĐÀO TẠO</span><h1>Quản lý lớp học</h1><p>Tổ chức lớp học, phân công giảng viên và theo dõi hoạt động học tập.</p></div>
      <Link className={`ui-button ui-button-primary ${styles.create}`} href="/admin/classes/new"><Plus size={18} aria-hidden="true" />Tạo lớp học</Link>
    </header>

    <dl className={styles.metrics}>{metrics.map(({ label, value, icon: Icon, tone }) => <div key={label} className={styles.metric}>
      <span className={styles.metricIcon} data-tone={tone}><Icon size={21} aria-hidden="true" /></span><div><dt>{label}</dt><dd>{available && value != null ? format(value) : '—'}</dd></div>
    </div>)}</dl>

    <Card className={styles.collection}>
      <div className={styles.collectionHeading}><div><h2>Danh sách lớp học</h2><p>Tìm và quản lý các lớp trong hệ thống.</p></div>{available && <span className={styles.total}>{total == null ? `${rows.length} lớp đã tải` : `${format(total)} lớp học`}</span>}</div>
      <div className={styles.toolbar}><CollectionToolbar state={state} searchLabel="Tìm lớp học" placeholder="Tìm tên lớp hoặc mô tả..." sorts={commonSorts} filters={[{ key: 'teacher_id', label: 'Giảng viên', source: 'teachers', options: [] }]} /></div>
      {error && <div className={styles.error} role="alert"><p>{error}</p><Button variant="outline" onClick={() => void onRetry()}>Thử lại</Button></div>}
      {loading ? <div className={styles.loading}><LoadingSkeleton rows={4} /></div> : !error && <>
        {rows.length ? <div className={styles.results}><Table label="Danh sách lớp học"><thead><tr><th scope="col">Lớp học</th><th scope="col">Giảng viên</th><th scope="col">Sinh viên</th><th scope="col">Đề thi</th><th scope="col">Ngày tạo</th><th scope="col">Thao tác</th></tr></thead><tbody>{rows.map(item => <tr key={item.id}>
          <td><div className={styles.course}><span className={styles.courseIcon}><BookOpen size={21} aria-hidden="true" /></span><div><Link className={styles.courseName} href={`/admin/classes/${item.id}`}>{item.name}</Link><p className={styles.description} title={item.description || undefined}>{item.description || 'Chưa có mô tả cho lớp học này.'}</p></div></div></td>
          <td><div className={styles.teacher}><span className={styles.avatar} aria-hidden="true">{item.teacher ? initials(item.teacher.full_name) : <Users size={16} />}</span><span>{item.teacher?.full_name || <span className={styles.unassigned}>Chưa phân công</span>}</span></div></td>
          <td><span className={styles.count}><Users size={14} aria-hidden="true" />{format(item.students_count)}</span></td>
          <td><span className={`${styles.count} ${styles.examCount}`}><FileText size={14} aria-hidden="true" />{format(item.exams_count)}</span></td>
          <td><span className={styles.date}><CalendarDays size={14} aria-hidden="true" /><time dateTime={item.created_at}>{new Date(item.created_at).toLocaleDateString('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh' })}</time></span></td>
          <td><div className={`row-actions ${styles.actions}`}><Link className={styles.edit} href={`/admin/classes/${item.id}`} aria-label={`Xem / Sửa lớp ${item.name}`}>Xem / Sửa<ArrowUpRight size={15} aria-hidden="true" /></Link><ActionMenu label={`Thao tác lớp ${item.name}`} items={[{ label: 'Xóa', tone: 'danger', onSelect: () => onDelete(item) }]} /></div></td>
        </tr>)}</tbody></Table></div> : <div className={styles.empty}><EmptySearchState mascot state={state} /></div>}
        <div className={styles.footer}><CollectionPagination state={state} total={total} count={rows.length} loading={loading} /></div>
      </>}
    </Card>
  </div>;
}
