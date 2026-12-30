'use client';
import { useState } from 'react';
import { api } from '@/lib/api';
import { readStudentList } from '@/lib/student-list-navigation';
import { useCollectionState,useServerCollection } from '@/lib/collections';
import { ConfirmDialog } from '@/components/ui';
import { friendlyError } from '@/lib/uiErrors';
import { TeacherClassList } from './TeacherClassList';
import { ClassCollectionList } from './ClassCollectionList';
import { AdminClassList } from './AdminClassList';
export type ClassRow={id:string;name:string;description:string|null;students_count:number;exams_count:number;created_at:string;teacher:{id:string;full_name:string;email:string}|null};
export function ClassCollection({role}:{role:'admin'|'teacher'|'student'}) {
  const state=useCollectionState({teacher_id:''});
  const result=useServerCollection<ClassRow>(state,params=>
    role === 'student' ? readStudentList('/student/classes', params) : api.classes.list(params));
  const [confirm,setConfirm]=useState<ClassRow|null>(null);const [busy,setBusy]=useState(false);const [error,setError]=useState('');
  async function remove(){if(!confirm||busy)return;setBusy(true);setError('');try{await api.classes.delete(confirm.id);setConfirm(null);await result.reload();}catch(cause){setError(friendlyError(cause));}finally{setBusy(false);}}
  if(role==='teacher') return <TeacherClassList state={state} rows={result.rows} total={result.total} loading={result.loading} error={result.error||error} onRetry={result.reload}/>;
  if(role==='student') return <ClassCollectionList audience="student" state={state} rows={result.rows} total={result.total} loading={result.loading} error={result.error||error} onRetry={result.reload}
    accessDenied={state.ready&&typeof window!=='undefined'&&new URLSearchParams(window.location.search).get('error')==='class_access'}/>;
  return <>
    <AdminClassList state={state} rows={result.rows} total={result.total} loading={result.loading} error={result.error} onRetry={result.reload} onDelete={item=>{setError('');setConfirm(item);}}/>
    <ConfirmDialog open={!!confirm} title="Xóa lớp học" description={`Xóa lớp ${confirm?.name??''}?`} confirmLabel="Xác nhận xóa" busy={busy} error={error} onCancel={()=>setConfirm(null)} onConfirm={()=>void remove()}>{confirm&&(confirm.students_count>0||confirm.exams_count>0)&&<p>Lớp có {confirm.students_count} sinh viên và {confirm.exams_count} đề thi được giao. Dữ liệu liên kết sẽ bị xóa theo lớp.</p>}</ConfirmDialog>
  </>;
}
