'use client';

import { useRef, useState, type FormEvent } from 'react';
import { useRouter } from 'next/navigation';
import { Plus } from 'lucide-react';
import { Button, HelperText, Input, Modal, Textarea } from '@/components/ui';
import { api } from '@/lib/api';
import { friendlyError } from '@/lib/uiErrors';
import { ClassCollectionList, type ClassCollectionListProps } from './ClassCollectionList';

export function TeacherClassList(props: ClassCollectionListProps) {
  const [creating, setCreating] = useState(false);
  return <>
    <ClassCollectionList {...props} audience="teacher" actions={
      <Button type="button" aria-haspopup="dialog" onClick={() => setCreating(true)}>
        <Plus size={18} aria-hidden="true" /> Tạo lớp học
      </Button>
    } />
    {creating && <CreateClassDialog onClose={() => setCreating(false)} />}
  </>;
}

function CreateClassDialog({ onClose }: { onClose: () => void }) {
  const router = useRouter();
  const submitting = useRef(false);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting.current || !name.trim()) return;
    submitting.current = true;
    setSaving(true);
    setError('');
    try {
      // The API assigns the signed-in teacher. No teacher ID comes from the form.
      const { data } = await api.classes.create({
        name: name.trim(),
        description: description.trim() || null,
      }) as { data: { id: string } };
      router.push(`/dashboard/classes/${data.id}`);
    } catch (cause) {
      submitting.current = false;
      setSaving(false);
      setError(friendlyError(cause, 'Không thể tạo lớp học. Vui lòng thử lại.'));
    }
  }

  return <Modal open title="Tạo lớp học" onClose={() => { if (!submitting.current) onClose(); }}>
    <form className="question-form" onSubmit={create}>
      <label><span>Tên lớp học <span aria-hidden="true">*</span></span>
        <Input required maxLength={255} placeholder="Ví dụ: Cơ sở dữ liệu – Nhóm 1"
          disabled={saving} value={name} onChange={event => setName(event.target.value)} />
      </label>
      <label>Mô tả (không bắt buộc)
        <Textarea rows={3} placeholder="Nội dung học phần, học kỳ hoặc lịch học"
          disabled={saving} value={description} onChange={event => setDescription(event.target.value)} />
      </label>
      <HelperText>Bạn sẽ phụ trách lớp này và có thể thêm sinh viên ngay sau khi tạo.</HelperText>
      {error && <p className="field-error" role="alert">{error}</p>}
      <div className="modal-actions">
        <Button type="button" variant="outline" disabled={saving} onClick={onClose}>Hủy</Button>
        <Button type="submit" disabled={!name.trim()} loading={saving}>{saving ? 'Đang tạo…' : 'Tạo lớp'}</Button>
      </div>
    </form>
  </Modal>;
}
