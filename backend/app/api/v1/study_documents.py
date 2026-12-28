"""Study attachments have no shared routes to class, exam or question-bank data."""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.deps import get_current_user
from app.api.responses import ok
from app.api.v1.question_documents import DocumentRoute, extract_in_worker
from app.api.v1.support_assistant import eligible, exam_guard, owned, provider_budget_available
from app.core.database import get_db
from app.models.entities import AIActivity, User
from app.services import question_document_drafts as storage
from app.services.question_document_extract import DocumentError, MAX_FILE_BYTES, validate_file
from app.services.study_documents import answer_document, passages

router = APIRouter(prefix='/support-assistant/sessions/{session_id}/documents', route_class=DocumentRoute)


class StudyRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=2000)
    page_from: int | None = Field(default=None, ge=1, le=200, strict=True)
    page_to: int | None = Field(default=None, ge=1, le=200, strict=True)
    section_title: str | None = Field(default=None, max_length=255)


def guard(db, user, session_id):
    eligible(user)
    exam_guard(db, user)
    row = owned(db, user, session_id)
    if row.status != 'AI_ACTIVE':
        raise HTTPException(409, 'Phiên chat đã đóng. Hãy bắt đầu cuộc trò chuyện mới.')
    return row


def scope(session_id):
    # Not a valid bank UUID. Both the actor and this chat must match on every read.
    return f'study:{session_id}'


@router.post('')
async def upload_study(session_id: UUID, document: UploadFile = File(...), db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    guard(db, user, session_id)
    actor = user.id
    db.rollback()
    try:
        content = await document.read(MAX_FILE_BYTES + 1)
        extension = validate_file(document.filename or '', document.content_type, content)
        result = await run_in_threadpool(extract_in_worker, content, extension)
    finally:
        await document.close()
    # Text only. Source previews open the file already selected in the user's browser.
    result.update(images=[], image_count=0)
    for s in result['sections']:
        s['image_ids'] = []
    session = await run_in_threadpool(storage.new_session, scope(session_id), actor, document.filename or '', result)
    public = storage.public_session(session)
    return ok({k: public[k] for k in ('id', 'filename', 'expires_at', 'file_type', 'page_count',
                                     'warnings', 'section_titles')})


@router.delete('/{document_id}')
def discard_study(session_id: UUID, document_id: UUID, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    eligible(user)
    with storage.document_session(document_id, scope(session_id), user.id):
        storage.remove_source(document_id)
        (storage.DOCUMENT_ROOT / f'{document_id}.json').unlink(missing_ok=True)
    return ok({'discarded': True})


@router.post('/{document_id}/ask')
def ask_study(session_id: UUID, document_id: UUID, body: StudyRequest, db: Session = Depends(get_db),
              user: User = Depends(get_current_user)):
    row = guard(db, user, session_id)
    with storage.document_session(document_id, scope(session_id), user.id) as session:
        candidates = passages(session, body.question, body.page_from, body.page_to, body.section_title)
    if not candidates:
        return ok({'mode': 'missing', 'claims': [], 'passage_count': 0})
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    if not provider_budget_available(db, row):
        raise DocumentError('AI_RATE_LIMITED', 'Đã đạt giới hạn hỏi đáp. Vui lòng thử lại sau.')
    db.add(AIActivity(id=uuid4(), feature='study', actor_id=user.id, session_id=session_id, role=row.role,
                      category='document', metrics={'passage_count': len(candidates)},
                      created_at=datetime.now(timezone.utc)))
    db.commit()
    result = answer_document(body.question, candidates)
    db.expire_all()
    guard(db, user, session_id)
    with storage.document_session(document_id, scope(session_id), user.id):
        return ok({**result, 'passage_count': len(candidates)})
