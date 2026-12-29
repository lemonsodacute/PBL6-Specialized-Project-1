"""Scope class labels to the viewer without changing exam access rules."""
import re

from sqlalchemy import select

from app.models.entities import Class, ClassEnrollment, ExamAssignment, UserRole


def exam_class_labels(db, exams, user, selected=None):
    titles = {exam.id: exam.title.casefold() for exam in exams}
    if not titles:
        return {}
    query = (select(ExamAssignment.exam_id, Class.id, Class.name)
             .join(Class, Class.id == ExamAssignment.class_id)
             .where(ExamAssignment.exam_id.in_(titles.keys())))
    student = user.role == UserRole.student
    if student:
        query = query.join(ClassEnrollment, ClassEnrollment.class_id == Class.id).where(
            ClassEnrollment.student_id == user.id)
        if selected is not None:
            query = query.where(Class.id == selected)
        query = query.order_by(ClassEnrollment.enrolled_at.desc(), Class.name, Class.id)

    grouped = {}
    for row in db.execute(query):
        grouped.setdefault(row.exam_id, []).append({'id': row.id, 'name': row.name})
    if student:
        for exam_id, labels in grouped.items():
            if len(labels) < 2:
                continue
            # Prefer the subject in "Subject – Exam title". For a shared exam
            # with no subject prefix, use the most recent matching enrollment.
            def match_length(label):
                subject = re.split(r'\s+[-–—·|]\s+', label['name'], maxsplit=1)[0].strip().casefold()
                return len(subject) if subject and re.match(re.escape(subject) + r'(?:\W|$)', titles[exam_id]) else 0
            grouped[exam_id] = [max(labels, key=match_length)]
    return grouped


def assigned_class_exams(class_id, user):
    query = select(ExamAssignment.exam_id).where(ExamAssignment.class_id == class_id)
    if user.role == UserRole.student:
        query = query.where(ExamAssignment.class_id.in_(
            select(ClassEnrollment.class_id).where(ClassEnrollment.student_id == user.id)))
    return query
