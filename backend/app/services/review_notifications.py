"""Publish only a short, in-app notice in the same transaction as the review."""
from uuid import uuid4
from sqlalchemy import update
from sqlalchemy.orm import Session
from app.models.entities import Exam, ExamAttempt, Notification, NotificationType, ReviewRequest, User, UserRole


def notify_review(db: Session, review: ReviewRequest, attempt: ExamAttempt, exam: Exam):
    proctor = review.kind == 'PROCTOR'
    subject = 'giải trình' if proctor else 'phúc khảo điểm'
    if review.status == 'PENDING':
        instructor = db.get(User, exam.created_by)
        if not instructor or instructor.role != UserRole.teacher:
            return
        recipient = instructor.id
        student = db.get(User, attempt.student_id)
        title = 'Có giải trình mới' if proctor else 'Có yêu cầu phúc khảo mới'
        message = f'{student.full_name} đã gửi {subject} cho bài thi “{exam.title}”.'
    else:
        recipient = attempt.student_id
        db.execute(update(Notification).where(Notification.related_review_id == review.id,
                   Notification.recipient_user_id == exam.created_by).values(is_read=True))
        result = 'Đã chấp nhận' if review.status == 'ACCEPTED' else 'Đã từ chối'
        title = f'{result} {subject}'
        message = f'Bài thi “{exam.title}” có phản hồi. Mở để xem chi tiết.'
    db.add(Notification(id=uuid4(), recipient_user_id=recipient, related_student_id=attempt.student_id,
        type=NotificationType.proctor_review if proctor else NotificationType.grade_review,
        title=title, message=message, related_review_id=review.id,
        related_exam_id=exam.id, related_attempt_id=attempt.id))
