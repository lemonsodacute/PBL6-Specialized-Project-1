"""One inbox item per recipient, exam and student. Detection events remain authoritative."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import String, case, cast, func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.models.entities import DetectionEvent, Exam, Notification, NotificationType, SeverityLevel, User

NON_AI_SOURCES = ('LEGACY', 'BROWSER', 'TAB_SWITCH', 'TEST_SIMULATOR')
RANK = {level.value: rank for rank, level in enumerate(SeverityLevel)}
GROUPED = Notification.proctor_updated_at.is_not(None)


def update_group(db, row, student, recipients):
    """Update only on a new accepted incident or an eligible severity increase."""
    updated_at = datetime.now(timezone.utc)
    severity = row.severity.value
    changed = False
    for recipient in sorted(recipients):
        values = dict(
            title='Cảnh báo AI giám sát', message=student.full_name,
            related_attempt_id=row.attempt_id, related_proctor_event_id=row.id,
            proctor_updated_at=updated_at, is_read=False,
        )
        highest = case(
            (case(RANK, value=Notification.severity, else_=-1) >= RANK[severity], Notification.severity),
            else_=severity,
        )
        key = dict(recipient_user_id=recipient, related_exam_id=row.exam_id, related_student_id=student.id)
        if RANK[severity] < RANK['medium']:
            # Preserve the existing medium+ threshold for the first inbox item.
            # An established group can also gain new low severity incidents.
            result = db.execute(update(Notification).filter_by(**key).where(GROUPED).values(**values, severity=highest))
            changed = changed or bool(result.rowcount)
            continue
        insert = pg_insert if db.get_bind().dialect.name == 'postgresql' else sqlite_insert
        db.execute(insert(Notification).values(
            **values, **key, id=uuid4(), type=NotificationType.violation_alert, severity=severity,
            created_at=updated_at,
        ).on_conflict_do_update(
            index_elements=['recipient_user_id', 'related_exam_id', 'related_student_id'],
            index_where=GROUPED, set_={**values, 'severity': highest},
        ))
        changed = True
    return changed


def summaries(db, notifications):
    """Load exact occurrence totals in one query for the visible inbox page."""
    groups = {(row.related_exam_id, row.related_student_id) for row in notifications
              if row.proctor_updated_at is not None and row.related_exam_id and row.related_student_id}
    if not groups:
        return {}
    last_seen = func.coalesce(DetectionEvent.last_seen, DetectionEvent.occurred_at)
    rows = db.execute(
        select(DetectionEvent.exam_id, DetectionEvent.student_id, User.full_name, Exam.title,
               DetectionEvent.event_type, func.sum(DetectionEvent.occurrence_count), func.max(last_seen),
               func.max(case(RANK, value=cast(DetectionEvent.severity, String), else_=-1)))
        .join(User, User.id == DetectionEvent.student_id)
        .join(Exam, Exam.id == DetectionEvent.exam_id)
        .where(tuple_(DetectionEvent.exam_id, DetectionEvent.student_id).in_(groups),
               DetectionEvent.is_simulated.is_(False), DetectionEvent.source.not_in(NON_AI_SOURCES))
        .group_by(DetectionEvent.exam_id, DetectionEvent.student_id, User.full_name, Exam.title, DetectionEvent.event_type)
        .order_by(DetectionEvent.event_type)
    )
    result = {}
    for exam_id, student_id, name, title, kind, count, latest, rank in rows:
        if latest.tzinfo is None:
            latest = latest.replace(tzinfo=timezone.utc)
        summary = result.setdefault((exam_id, student_id), {
            'student_name': name, 'exam_title': title, 'total': 0, 'by_type': {},
            'last_seen': latest, 'highest_severity': list(RANK)[rank],
        })
        summary['total'] += count
        summary['by_type'][kind] = count
        summary['last_seen'] = max(summary['last_seen'], latest)
        if rank > RANK[summary['highest_severity']]:
            summary['highest_severity'] = list(RANK)[rank]
    return result
