from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4
from fastapi import APIRouter, BackgroundTasks, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.api.deps import current_user, roles
from app.api.responses import ok
from app.core.database import get_db
from app.models.entities import (Answer, AttemptStatus, DetectionEvent, Exam, ExamAttempt, ExamQuestion,
    NotebookNote, PracticeSession, Question, ReviewRequest, User, UserRole)
from app.services import learning as service
from app.services.review_notifications import notify_review
from app.services.audit import record_audit
from app.services.grading import _mcq_correct, grade_attempt
from app.proctoring.contracts import ObjectCorrection, ReviewEvent
from app.proctoring.local_policy import REVIEWED_OBJECTS
from app.services.proctor_lock import student_visible_alert

router = APIRouter(prefix='/learning')
student = roles(UserRole.student)
manager = roles(UserRole.teacher)


class Payload(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, allow_inf_nan=False)


class NoteInput(Payload):
    attempt_id: UUID
    note: str = Field(default='', max_length=2000)
    mastered: bool = False


@router.get('/notebook')
def notebook(topic: str | None = Query(None, max_length=255), page: int = Query(1, ge=1),
             limit: int = Query(20, ge=1, le=50), db: Session = Depends(get_db), user: User = Depends(student)):
    rows = service.notebook_rows(db, user.id)
    topics = sorted({row[3].topic for row in rows if row[3].topic})
    if topic:
        rows = [row for row in rows if row[3].topic == topic]
    return {'data': [service.question_data(row) for row in rows[(page-1)*limit:page*limit]],
            'meta': {'total': len(rows), 'page': page, 'limit': limit, 'topics': topics}}


@router.put('/notebook/{question_id}')
def note(question_id: UUID, body: NoteInput, db: Session = Depends(get_db), user: User = Depends(student)):
    # Serialize per-student upserts without a race on the composite primary key.
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    service.practice_source(db, user.id, body.attempt_id, question_id)
    row = db.get(NotebookNote, (user.id, question_id))
    if not row:
        row = NotebookNote(student_id=user.id, question_id=question_id); db.add(row)
    row.note, row.mastered, row.updated_at = body.note, body.mastered, service.now()
    db.commit()
    return ok({'note': row.note, 'mastered': row.mastered})


class PracticeInput(Payload):
    topic: str | None = Field(default=None, max_length=255)
    count: int = Field(default=10, ge=1, le=30)


class PracticeAnswer(Payload):
    question_id: UUID
    selected: list[str] = Field(max_length=30)


class PracticeSubmit(Payload):
    answers: list[PracticeAnswer] = Field(max_length=30)


def practice_data(db, row):
    rows = [service.practice_source(db, row.student_id, UUID(item['attempt_id']), UUID(item['question_id'])) for item in row.items]
    return {'id': row.id, 'created_at': row.created_at, 'submitted_at': row.submitted_at,
            'correct_count': row.correct_count, 'total': len(rows),
            'questions': [service.question_data(item, reveal=row.submitted_at is not None) for item in rows],
            'responses': row.responses if row.submitted_at else None}


@router.post('/practice')
def start_practice(body: PracticeInput, db: Session = Depends(get_db), user: User = Depends(student)):
    import secrets
    rows = service.notebook_rows(db, user.id, body.topic, include_mastered=False)
    if not rows:
        service.fail('Chưa có câu sai được công bố để luyện tập, hoặc bạn đã đánh dấu nắm vững tất cả câu.')
    chosen = secrets.SystemRandom().sample(rows, min(len(rows), body.count))
    row = PracticeSession(id=uuid4(), student_id=user.id,
        items=[{'attempt_id': str(item[0].id), 'question_id': str(item[3].id)} for item in chosen])
    db.add(row); db.commit()
    return ok(practice_data(db, row))


@router.get('/practice')
def practice_history(db: Session = Depends(get_db), user: User = Depends(student)):
    rows = db.scalars(select(PracticeSession).where(PracticeSession.student_id == user.id)
                      .order_by(PracticeSession.created_at.desc()).limit(30))
    return ok([{'id': row.id, 'created_at': row.created_at, 'submitted_at': row.submitted_at,
                'correct_count': row.correct_count, 'total': len(row.items)} for row in rows])


@router.get('/practice/{session_id}')
def get_practice(session_id: UUID, db: Session = Depends(get_db), user: User = Depends(student)):
    row = db.get(PracticeSession, session_id)
    if not row or row.student_id != user.id:
        service.fail('Không tìm thấy lượt luyện tập.', 404)
    return ok(practice_data(db, row))


@router.post('/practice/{session_id}/submit')
def submit_practice(session_id: UUID, body: PracticeSubmit, db: Session = Depends(get_db), user: User = Depends(student)):
    row = db.scalar(select(PracticeSession).where(PracticeSession.id == session_id).with_for_update())
    if not row or row.student_id != user.id:
        service.fail('Không tìm thấy lượt luyện tập.', 404)
    if row.submitted_at:
        return ok(practice_data(db, row))
    inputs = {str(item.question_id): item.selected for item in body.answers}
    identifiers = {item['question_id'] for item in row.items}
    if len(inputs) != len(body.answers) or not set(inputs).issubset(identifiers):
        service.fail('Danh sách câu trả lời không hợp lệ.', 422)
    results = []
    for item in row.items:
        source = service.practice_source(db, user.id, UUID(item['attempt_id']), UUID(item['question_id']))
        question = source[3]
        selected = inputs.get(item['question_id'], [])
        options = question.options_json or []
        if isinstance(options, dict): options = options.get('options', [])
        choices = {option if isinstance(option, str) else str(option.get('id', option.get('value', '')))
                   for option in options if isinstance(option, (str, dict))}
        if len(set(selected)) != len(selected) or not set(selected).issubset(choices) or (question.type.value == 'mcq_single' and len(selected) > 1):
            service.fail('Lựa chọn trả lời không hợp lệ.', 422)
        content = {'selected_option_id': selected[0] if len(selected) == 1 else None} if question.type.value == 'mcq_single' else {'selected_option_ids': selected}
        correct = bool(selected) and _mcq_correct(question, content)
        results.append({'question_id': str(question.id), 'selected': selected, 'is_correct': correct})
    row.responses, row.correct_count, row.submitted_at = results, sum(item['is_correct'] for item in results), service.now()
    db.commit()
    return ok(practice_data(db, row))


class ReviewInput(Payload):
    kind: Literal['GRADE', 'PROCTOR']
    attempt_id: UUID
    question_id: UUID | None = None
    event_id: UUID | None = None
    reason: str = Field(min_length=10, max_length=4000)

    @model_validator(mode='after')
    def target(self):
        if (self.kind == 'GRADE' and (self.question_id is None or self.event_id is not None)) or (
            self.kind == 'PROCTOR' and (self.event_id is None or self.question_id is not None)):
            raise ValueError('Chọn đúng một câu hỏi hoặc cảnh báo cần xem xét.')
        return self


def review_data(db, row):
    attempt = db.get(ExamAttempt, row.attempt_id)
    exam = db.get(Exam, attempt.exam_id)
    student_row = db.get(User, attempt.student_id)
    event = db.get(DetectionEvent, row.event_id) if row.event_id else None
    question = db.get(Question, row.question_id) if row.question_id else None
    link = db.scalar(select(ExamQuestion).where(ExamQuestion.exam_id == exam.id, ExamQuestion.question_id == row.question_id)) if question else None
    answer = db.scalar(select(Answer).where(Answer.attempt_id == attempt.id, Answer.question_id == row.question_id)) if question else None
    reviewer = db.get(User, row.reviewed_by) if row.reviewed_by else None
    return {key: getattr(row, key) for key in ('id','kind','attempt_id','question_id','event_id','reason','status','response','previous_points','revised_points','reviewed_at','created_at')} | {
        'exam_id': exam.id, 'exam_title': exam.title, 'student_name': student_row.full_name,
        'student_code': student_row.student_code, 'reviewer_name': reviewer.full_name if reviewer else None,
        'target_label': question.content if question else event.message if event else 'Cảnh báo',
        'current_points': answer.points_awarded if answer else 0 if link else None,
        'max_points': link.points if link else None, 'event_version': event.review_version if event else None,
        'event_status': event.status if event else None,
        'object_event_type': event.event_type if event and event.provider == 'local_yolo'
            and event.event_type in REVIEWED_OBJECTS else None}


@router.get('/reviews')
def reviews(kind: Literal['GRADE','PROCTOR'] | None = None, status: Literal['PENDING','ACCEPTED','REJECTED'] | None = None,
            review_id: UUID | None = None, attempt_id: UUID | None = None, page: int = Query(1, ge=1), limit: int = Query(20, ge=1, le=50),
            db: Session = Depends(get_db), user: User = Depends(current_user)):
    query = select(ReviewRequest).join(ExamAttempt, ExamAttempt.id == ReviewRequest.attempt_id).join(Exam, Exam.id == ExamAttempt.exam_id).where(Exam.deleted_at.is_(None))
    if user.role == UserRole.student: query = query.where(ExamAttempt.student_id == user.id)
    elif user.role == UserRole.teacher: query = query.where(Exam.created_by == user.id)
    else: service.fail('Chỉ sinh viên và giảng viên có thể xem yêu cầu.', 403)
    if review_id: query = query.where(ReviewRequest.id == review_id)
    if kind: query = query.where(ReviewRequest.kind == kind)
    if status: query = query.where(ReviewRequest.status == status)
    if attempt_id: query = query.where(ReviewRequest.attempt_id == attempt_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(ReviewRequest.created_at.desc(), ReviewRequest.id).offset((page-1)*limit).limit(limit))
    return ok([review_data(db, row) for row in rows], total=total, page=page, limit=limit)


@router.post('/reviews')
def create_review(body: ReviewInput, db: Session = Depends(get_db), user: User = Depends(student)):
    attempt, exam = service.attempt_access(db, body.attempt_id, user, lock=True)
    if body.kind == 'GRADE':
        if attempt.status not in service.FINISHED:
            service.fail('Chỉ phúc khảo bài đã nộp và không bị tạm khóa.')
        link = db.scalar(select(ExamQuestion).where(ExamQuestion.exam_id == exam.id, ExamQuestion.question_id == body.question_id))
        if not link: service.fail('Câu hỏi không thuộc bài thi.', 404)
        answer = db.scalar(select(Answer).where(Answer.attempt_id == attempt.id, Answer.question_id == body.question_id))
        if answer and answer.points_awarded is None:
            service.fail('Câu này đang chờ chấm. Bạn có thể phúc khảo sau khi có điểm.')
        existing = db.scalar(select(ReviewRequest).where(ReviewRequest.attempt_id == attempt.id, ReviewRequest.question_id == body.question_id))
    else:
        event = db.scalar(select(DetectionEvent).where(DetectionEvent.id == body.event_id,
            DetectionEvent.attempt_id == attempt.id, DetectionEvent.is_simulated.is_(False), student_visible_alert()))
        if not event:
            service.fail('Không tìm thấy cảnh báo của bài làm.', 404)
        existing = db.scalar(select(ReviewRequest).where(ReviewRequest.event_id == event.id))
        if existing and existing.reason == body.reason:
            return ok(review_data(db, existing))
        if event.status == 'DISMISSED':
            service.fail('Giám thị đã hủy lỗi này.')
    if existing:
        service.fail('Bạn đã gửi yêu cầu cho mục này. Theo dõi phản hồi trong danh sách yêu cầu.')
    row = ReviewRequest(id=uuid4(), **body.model_dump(), status='PENDING')
    db.add(row)
    db.flush()
    notify_review(db, row, attempt, exam)
    record_audit(db, action='learning_review_requested', user_id=user.id, entity_type='learning_review', entity_id=row.id,
                 metadata={'kind': body.kind, 'attempt_id': str(attempt.id)})
    db.commit()
    return ok(review_data(db, row))


class DecisionInput(Payload):
    status: Literal['ACCEPTED', 'REJECTED']
    response: str = Field(min_length=5, max_length=4000)
    points: Decimal | None = Field(default=None, ge=0, max_digits=6, decimal_places=2)
    expected_points: Decimal | None = None
    expected_event_version: int | None = Field(default=None, ge=0)
    correction: ObjectCorrection | None = None


@router.post('/reviews/{review_id}/decision')
def decide(review_id: UUID, body: DecisionInput, background: BackgroundTasks, db: Session = Depends(get_db), user: User = Depends(manager)):
    row = db.get(ReviewRequest, review_id)
    if not row: service.fail('Không tìm thấy yêu cầu.', 404)
    attempt, exam = service.attempt_access(db, row.attempt_id, user, lock=True)
    db.refresh(row, with_for_update=True)
    if row.status != 'PENDING': service.fail('Yêu cầu đã được xử lý. Vui lòng tải lại.')
    if body.correction and (row.kind != 'PROCTOR' or body.status != 'ACCEPTED'):
        service.fail('Chỉ ghi nhãn sửa khi chấp nhận báo cáo nhận diện sai.', 422)
    if row.kind == 'GRADE':
        if attempt.status not in service.FINISHED: service.fail('Bài làm chưa ở trạng thái được phúc khảo.')
        link = db.scalar(select(ExamQuestion).where(ExamQuestion.exam_id == exam.id, ExamQuestion.question_id == row.question_id))
        if not link: service.fail('Câu hỏi không còn trong đề.', 404)
        answer = db.scalar(select(Answer).where(Answer.attempt_id == attempt.id, Answer.question_id == row.question_id).with_for_update())
        current = answer.points_awarded if answer else Decimal('0')
        if current != body.expected_points: service.fail('Điểm đã thay đổi. Tải lại trước khi xử lý phúc khảo.')
        row.previous_points = current
        if body.status == 'ACCEPTED':
            if body.points is None or body.points > link.points: service.fail('Điểm mới phải nằm trong thang điểm câu hỏi.', 422)
            if not answer:
                answer = Answer(id=uuid4(), attempt_id=attempt.id, question_id=row.question_id); db.add(answer)
            answer.points_awarded, answer.graded_by, answer.graded_at = body.points, user.id, service.now()
            question = db.get(Question, row.question_id)
            answer.is_correct = None if question.type.value == 'essay' else body.points == link.points
            db.flush(); grade_attempt(db, attempt)
            row.revised_points = body.points
        else:
            row.revised_points = current
    else:
        from app.services import proctor_events, proctor_realtime
        event = db.scalar(select(DetectionEvent).where(DetectionEvent.id == row.event_id).with_for_update())
        if not event or event.review_version != body.expected_event_version:
            service.fail('Cảnh báo đã thay đổi. Tải lại trước khi xử lý giải trình.')
        if body.status == 'ACCEPTED':
            _, changed = proctor_events.review(db, event.id, user, ReviewEvent(status='DISMISSED', correction=body.correction,
                note=body.response[:1000], expected_version=event.review_version), resolve_request=False)
            if changed:
                message = proctor_realtime.change(db, event, 'proctor_event_reviewed')
                if db.bind.dialect.name != 'postgresql':
                    background.add_task(proctor_realtime.deliver, message)
    row.status, row.response, row.reviewed_by, row.reviewed_at = body.status, body.response, user.id, service.now()
    notify_review(db, row, attempt, exam)
    record_audit(db, action='learning_review_decided', user_id=user.id, entity_type='learning_review', entity_id=row.id,
                 metadata={'status': row.status, 'previous_points': str(row.previous_points), 'revised_points': str(row.revised_points), 'response': row.response})
    db.commit()
    return ok(review_data(db, row))


@router.get('/alerts')
def my_alerts(attempt_id: UUID | None = None, page: int = Query(1, ge=1), limit: int = Query(20, ge=1, le=50),
              db: Session = Depends(get_db), user: User = Depends(student)):
    query = (select(DetectionEvent, Exam.title, ReviewRequest.id, ExamAttempt.attempt_number).join(ExamAttempt, ExamAttempt.id == DetectionEvent.attempt_id)
        .join(Exam, Exam.id == ExamAttempt.exam_id).outerjoin(ReviewRequest, ReviewRequest.event_id == DetectionEvent.id)
        .where(ExamAttempt.student_id == user.id, Exam.deleted_at.is_(None), DetectionEvent.is_simulated.is_(False),
               student_visible_alert() | ((DetectionEvent.status == 'DISMISSED') & (
                   ReviewRequest.id.is_not(None) | DetectionEvent.metadata_json['previously_confirmed'].as_boolean().is_(True)))))
    if attempt_id: query = query.where(ExamAttempt.id == attempt_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(query.order_by(DetectionEvent.occurred_at.desc(), DetectionEvent.id).offset((page-1)*limit).limit(limit))
    return ok([{'id': row.id, 'attempt_id': row.attempt_id, 'exam_title': title, 'message': row.message,
                'attempt_number': number, 'occurrence_count': row.occurrence_count,
                'event_type': row.event_type, 'occurred_at': row.occurred_at, 'status': row.status,
                'review_note': row.review_note, 'request_id': request_id} for row, title, request_id, number in rows], total=total, page=page, limit=limit)
