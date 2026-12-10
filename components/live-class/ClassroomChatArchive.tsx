'use client';
import { useState } from 'react';
import { useAuth } from '@/components/auth/AuthContext';
import { Button, Card } from '@/components/ui';
import { MeetingChat } from './MeetingChat';
import { useClassroomChat } from './useClassroomChat';

function History({ id }: { id: string }) {
  const { user } = useAuth();
  const chat = useClassroomChat(id);
  return <div style={{ height: 'min(650px, 75dvh)', display: 'flex', flexDirection: 'column' }}><MeetingChat id={id} chat={chat} userId={user?.id} canChat={false} connected={false} readOnly/></div>;
}

export function ClassroomChatArchive({ id }: { id: string }) {
  const [open, setOpen] = useState(false);
  return <Card><h2>Trò chuyện và tài liệu</h2><Button variant="outline" aria-expanded={open} onClick={() => setOpen(value => !value)}>{open ? 'Ẩn trò chuyện' : 'Xem trò chuyện và tài liệu'}</Button>{open && <History id={id}/>}</Card>;
}
