from datetime import datetime, timezone
from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from app.models.entities import (Answer, AttemptStatus, Exam, ExamAttempt, ExamQuestion, ExamStatus,
                                 NotebookNote, Question, QuestionType, UserRole)
from app.schemas.content import QuestionForStudent, student_safe_options

FINISHED = (AttemptStatus.submitted, AttemptStatus.auto_submitted)


def now():
    return datetime.now(timezone.utc)


def fail(message, status=409):
    raise HTTPException(status, detail={'code': 'LEARNING_REQUEST_INVALID', 'message': message})


def attempt_access(db, identifier, user, *, lock=False):
    query = select(ExamAttempt).where(ExamAttempt.id == identifier)
    attempt = db.scalar(query.with_for_update().execution_options(populate_existing=True) if lock else query)
    exam = db.get(Exam, attempt.exam_id) if attempt else None
    if not attempt or not exam or exam.deleted_at or (
        user.role == UserRole.student and attempt.student_id != user.id
    ) or (user.role == UserRole.teacher and exam.created_by != user.id):
        fail('Không tìm thấy bài làm hoặc bạn không có quyền truy cập.', 404)
    return attempt, exam


def released(exam):
    """Whether students may see the answer key: the teacher allowed review, and the exam is over
    (or the teacher set an explicit show_answers override)."""
    if not exam.allow_review:
        return False
    settings = exam.extra_settings_json if isinstance(exam.extra_settings_json, dict) else {}
    if 'show_answers' in settings:
        return bool(settings['show_answers'])
    # Exams with attempts cannot be edited to "closed", so the end time also counts as over.
    end = exam.end_time if exam.end_time.tzinfo else exam.end_time.replace(tzinfo=timezone.utc)
    return exam.status == ExamStatus.closed or now() > end


def notebook_query(student_id):
    # Include unanswered MCQs, but never ungraded essays or temporarily locked attempts.
    return (select(ExamAttempt, Exam, ExamQuestion, Question, Answer, NotebookNote)
        .join(Exam, Exam.id == ExamAttempt.exam_id)
        .join(ExamQuestion, ExamQuestion.exam_id == Exam.id)
        .join(Question, Question.id == ExamQuestion.question_id)
        .outerjoin(Answer, and_(Answer.attempt_id == ExamAttempt.id, Answer.question_id == Question.id))
        .outerjoin(NotebookNote, and_(NotebookNote.student_id == student_id, NotebookNote.question_id == Question.id))
        .where(ExamAttempt.student_id == student_id, ExamAttempt.status.in_(FINISHED), Exam.deleted_at.is_(None),
               Question.type.in_((QuestionType.mcq_single, QuestionType.mcq_multi)),
               or_(Answer.is_correct.is_(False), Answer.id.is_(None)))
        .order_by(ExamAttempt.submitted_at.desc(), ExamQuestion.order_index))


def notebook_rows(db, student_id, topic=None, *, include_mastered=True):
    query = notebook_query(student_id)
    if topic:
        query = query.where(Question.topic == topic)
    seen, result = set(), []
    for row in db.execute(query):
        attempt, exam, link, question, answer, note = row
        if question.id in seen or not released(exam):
            continue
        seen.add(question.id)
        if not include_mastered and note and note.mastered:
            continue
        result.append(row)
    return result


def practice_source(db, student_id, attempt_id, question_id):
    row = db.execute(notebook_query(student_id).where(ExamAttempt.id == attempt_id, Question.id == question_id)).first()
    if not row or not released(row[1]):
        fail('Câu hỏi không còn được phép ôn tập. Vui lòng tạo lượt luyện tập mới.', 403)
    return row


def question_data(row, *, reveal=True):
    attempt, exam, link, question, answer, note = row
    safe = QuestionForStudent.model_validate(question).model_dump(mode='json')
    data = {'question_id': question.id, 'attempt_id': attempt.id, 'exam_title': exam.title,
            'content': question.content, 'type': question.type, 'topic': question.topic,
            'options_json': student_safe_options(safe['options_json']), 'images': safe['images'], 'note': note.note if note else '',
            'mastered': note.mastered if note else False}
    if reveal:
        data.update(student_answer=answer.answer_content if answer else None,
                    correct_answer=question.correct_answer_json, explanation=question.explanation)
    return data
