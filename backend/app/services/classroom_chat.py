"""Bounded, private attachments and ordered chat history for a meeting."""
from datetime import datetime, timezone
from io import BytesIO
from pathlib import PurePosixPath
import unicodedata
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException
from sqlalchemy import func, select
from app.models.classroom_chat import ClassroomChatMessage

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_ROOM_FILE_BYTES = 100 * 1024 * 1024
FILE_TYPES = {
    '.pdf': 'application/pdf', '.txt': 'text/plain', '.csv': 'text/csv',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
}


def fail(status, code, message):
    raise HTTPException(status, detail={'code': code, 'message': message})


def validate_file(filename, data):
    name = PurePosixPath((filename or '').replace('\\', '/')).name
    name = ''.join(c for c in name if not unicodedata.category(c).startswith('C')).strip()
    extension = PurePosixPath(name).suffix.lower()
    if not name or len(name) > 180 or extension not in FILE_TYPES:
        fail(422, 'UNSUPPORTED_CLASSROOM_FILE', 'Chọn PDF, DOCX, XLSX, PPTX, TXT, CSV, PNG hoặc JPG; tên file tối đa 180 ký tự.')
    if not data:
        fail(422, 'EMPTY_FILE', 'Tài liệu đang trống.')
    if len(data) > MAX_FILE_BYTES:
        fail(413, 'CLASSROOM_FILE_TOO_LARGE', 'Mỗi tài liệu tối đa 10 MB.')
    valid = False
    if extension == '.pdf':
        valid = data.startswith(b'%PDF-')
    elif extension == '.png':
        valid = data.startswith(b'\x89PNG\r\n\x1a\n')
    elif extension in ('.jpg', '.jpeg'):
        valid = data.startswith(b'\xff\xd8\xff')
    elif extension in ('.txt', '.csv'):
        try:
            data.decode('utf-8-sig')
            valid = b'\x00' not in data
        except UnicodeDecodeError:
            pass
    else:
        try:
            with ZipFile(BytesIO(data)) as archive:
                names = set(archive.namelist())
                root = {'.docx': 'word/document.xml', '.xlsx': 'xl/workbook.xml', '.pptx': 'ppt/presentation.xml'}[extension]
                valid = '[Content_Types].xml' in names and root in names and not any(n.lower().endswith('vbaproject.bin') for n in names)
        except (BadZipFile, ValueError):
            pass
    if not valid:
        fail(422, 'INVALID_CLASSROOM_FILE', 'Nội dung file không khớp định dạng hoặc file không được hỗ trợ.')
    return name, FILE_TYPES[extension]


def serialize(message):
    at = message.created_at
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return {'id': str(message.id), 'sequence': message.sequence,
            'sender': str(message.sender_id) if message.sender_id else '', 'name': message.sender_name,
            'text': message.text, 'time': int(at.timestamp() * 1000),
            'file': {'name': message.file_name, 'size': message.file_size, 'type': message.file_type} if message.file_name else None}


def previous(db, session_id, user_id, client_id):
    if client_id is None:
        return None
    return db.scalar(select(ClassroomChatMessage).where(ClassroomChatMessage.live_class_id == session_id,
                     ClassroomChatMessage.sender_id == user_id, ClassroomChatMessage.client_id == client_id))


def save(db, item, user, text, client_id, *, filename=None, data=None):
    # Caller holds the meeting row lock: sequence, quota and retry checks are atomic.
    row = previous(db, item.id, user.id, client_id)
    if row:
        return row
    file_fields = {}
    if data is not None:
        name, content_type = validate_file(filename, data)
        used = db.scalar(select(func.coalesce(func.sum(ClassroomChatMessage.file_size), 0)).where(ClassroomChatMessage.live_class_id == item.id))
        if used + len(data) > MAX_ROOM_FILE_BYTES:
            fail(413, 'CLASSROOM_FILES_FULL', 'Tài liệu của buổi học đã đạt giới hạn 100 MB.')
        file_fields = {'file_name': name, 'file_type': content_type, 'file_size': len(data), 'file_data': data}
    sequence = 1 + db.scalar(select(func.coalesce(func.max(ClassroomChatMessage.sequence), 0)).where(ClassroomChatMessage.live_class_id == item.id))
    row = ClassroomChatMessage(id=uuid4(), live_class_id=item.id, sender_id=user.id, sender_name=user.full_name,
                               client_id=client_id or uuid4(), sequence=sequence, text=text.strip(),
                               created_at=datetime.now(timezone.utc), **file_fields)
    db.add(row)
    db.commit()
    return row
