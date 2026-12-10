from typing import Literal
from uuid import UUID, uuid4
from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import Field
from sqlalchemy.orm import Session
from app.api.deps import current_user, roles
from app.api.responses import ok
from app.api.v1.class_recordings import recording
from app.core.config import get_settings
from app.core.database import get_db
from app.models.entities import RecordingSummary, User, UserRole
from app.services import lesson_summaries as service
from app.services.ai_provider import AIProviderError, OpenAICompatibleClient, provider_configured
from app.services.audit import record_audit
from app.services.classroom_attendance import utc
from app.services.learning import fail, now

router = APIRouter()
manager = roles(UserRole.admin, UserRole.teacher)


def public(row, managed):
    if not row or (not managed and row.status != 'PUBLISHED'): return None
    data = {key: getattr(row, key) for key in ('recording_id','status','version','content','published_at','updated_at')}
    if managed:
        data.update(transcript=row.transcript, source=row.source, error_message=row.error_message)
    return data


@router.get('/recordings/{recording_id}/summary')
def detail(recording_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    recording(db, recording_id, user)
    managed = user.role != UserRole.student
    row = db.get(RecordingSummary, recording_id)
    settings = get_settings()
    stale = bool(row and row.status == 'PROCESSING' and (now()-utc(row.updated_at)).total_seconds() > settings.RECORDING_SUMMARY_TIMEOUT_SECONDS+120)
    return ok({'summary': public(row, managed), 'can_manage': managed,
        'can_generate': managed and provider_configured(settings),
        'audio_available': managed and bool(service.ffmpeg_executable(settings.RECORDING_SUMMARY_FFMPEG)), 'can_retry': managed and stale})


class GenerateInput(service.StrictModel):
    source: Literal['recording','transcript'] = 'recording'
    transcript: str | None = Field(default=None, min_length=30, max_length=200000)
    expected_version: int = Field(default=0, ge=0)


@router.post('/recordings/{recording_id}/summary/generate', status_code=202)
def generate(recording_id: UUID, body: GenerateInput, tasks: BackgroundTasks,
             db: Session = Depends(get_db), user: User = Depends(manager)):
    media, _ = recording(db, recording_id, user, manage=True)
    if media.status not in ('READY','PUBLISHED','UNPUBLISHED'): fail('Bản ghi chưa sẵn sàng.')
    row = db.get(RecordingSummary, recording_id)
    settings = get_settings()
    if row and row.status == 'PROCESSING' and (now()-utc(row.updated_at)).total_seconds() <= settings.RECORDING_SUMMARY_TIMEOUT_SECONDS+120:
        fail('Bản ghi đang được xử lý. Vui lòng chờ kết quả.')
    if body.expected_version != (row.version if row else 0): fail('Nội dung đã thay đổi. Vui lòng tải lại.')
    if body.source == 'transcript' and not body.transcript: fail('Nhập bản chép lời của buổi học.', 422)
    if body.source == 'recording' and not service.ffmpeg_executable(settings.RECORDING_SUMMARY_FFMPEG):
        fail('Máy chủ chưa có FFmpeg. Hãy nhập bản chép lời hoặc cấu hình bộ xử lý âm thanh.', 503)
    try: OpenAICompatibleClient(settings).validate_config()
    except AIProviderError as exc: fail(exc.message, 503)
    if not row:
        row = RecordingSummary(recording_id=recording_id, version=0); db.add(row)
    row.status, row.job_id, row.source = 'PROCESSING', uuid4(), body.source
    row.transcript = body.transcript if body.source == 'transcript' else None
    row.content, row.published_at, row.error_message = None, None, None
    row.updated_by, row.updated_at, row.version = user.id, now(), row.version+1
    record_audit(db, action='lesson_summary_requested', user_id=user.id, entity_type='class_recording', entity_id=recording_id,
                 metadata={'source': body.source, 'version': row.version})
    db.commit()
    tasks.add_task(service.run_job, recording_id, row.job_id, user.id)
    return ok(public(row, True))


class EditInput(service.StrictModel):
    expected_version: int = Field(ge=1)
    content: service.SummaryContent


@router.put('/recordings/{recording_id}/summary')
def edit(recording_id: UUID, body: EditInput, db: Session = Depends(get_db), user: User = Depends(manager)):
    media, _ = recording(db, recording_id, user, manage=True)
    row = db.get(RecordingSummary, recording_id)
    if not row or row.status == 'PROCESSING' or row.version != body.expected_version: fail('Nội dung đã thay đổi hoặc đang xử lý. Vui lòng tải lại.')
    try: content = service.validate_content(body.content.model_dump(), row.transcript or '', media.duration_seconds)
    except ValueError: fail('Kiểm tra nội dung, thứ tự mốc thời gian và trích dẫn từ bản chép lời.', 422)
    row.content, row.status, row.published_at = content, 'DRAFT', None
    row.updated_at, row.updated_by, row.version = now(), user.id, row.version+1
    record_audit(db, action='lesson_summary_edited', user_id=user.id, entity_type='class_recording', entity_id=recording_id, metadata={'version': row.version})
    db.commit()
    return ok(public(row, True))


class PublishInput(service.StrictModel):
    expected_version: int = Field(ge=1)
    publish: bool


@router.post('/recordings/{recording_id}/summary/publication')
def publication(recording_id: UUID, body: PublishInput, db: Session = Depends(get_db), user: User = Depends(manager)):
    media, _ = recording(db, recording_id, user, manage=True)
    row = db.get(RecordingSummary, recording_id)
    if not row or row.status not in ('DRAFT','PUBLISHED') or not row.content or row.version != body.expected_version:
        fail('Bản tóm tắt chưa sẵn sàng hoặc đã thay đổi. Vui lòng tải lại.')
    if body.publish and media.status != 'PUBLISHED': fail('Công khai bản ghi trước khi chia sẻ tóm tắt với sinh viên.')
    row.status, row.published_at = ('PUBLISHED', now()) if body.publish else ('DRAFT', None)
    row.updated_at, row.updated_by, row.version = now(), user.id, row.version+1
    record_audit(db, action='lesson_summary_published' if body.publish else 'lesson_summary_unpublished',
                 user_id=user.id, entity_type='class_recording', entity_id=recording_id, metadata={'version': row.version})
    db.commit()
    return ok(public(row, True))
