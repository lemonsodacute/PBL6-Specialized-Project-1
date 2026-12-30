"""Immediate threshold lock with an audited teacher-controlled reopening."""
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, func, exists
from app.models.entities import (AuditLog, DetectionEvent, Exam, ExamAttempt, ExamStatus,
    AttemptStatus, ProctorEventReceipt, ViolationLog, ProctoringSession)
from app.proctoring.local_policy import REVIEWED_OBJECTS
from app.services.audit import record_audit


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def student_visible_alert():
    """Every alert except a detection that still needs a teacher's review."""
    reason = DetectionEvent.metadata_json['review_reason'].as_string()
    # Events stored before held objects counted at once carry these reasons.
    held = ((DetectionEvent.provider == 'local_yolo')
            & DetectionEvent.event_type.in_(REVIEWED_OBJECTS)
            & (DetectionEvent.metadata_json['object_context'].as_string() == 'foreground')
            & reason.in_(['low_confidence', 'clipped']))
    return reason.is_(None) | held | (DetectionEvent.status == 'CONFIRMED')


def active_student_alert():
    """What the student is warned about is exactly what counts toward the lock."""
    return (DetectionEvent.status != 'DISMISSED') & student_visible_alert()


def _browser_filter(attempt_id):
    # Browser envelopes mirror ViolationLog; count the original exactly once.
    # All receipt IDs of a dismissed aggregate are excluded, not just its first.
    dismissed = exists(select(ProctorEventReceipt.external_id).join(
        DetectionEvent, DetectionEvent.id == ProctorEventReceipt.event_id).where(
            ProctorEventReceipt.attempt_id == attempt_id,
            ProctorEventReceipt.provider == 'browser_signals',
            ProctorEventReceipt.external_id == ViolationLog.id,
            DetectionEvent.status == 'DISMISSED'))
    return (ViolationLog.attempt_id == attempt_id) & ~dismissed


def _ai_filter(attempt_id):
    return ((DetectionEvent.attempt_id == attempt_id) & DetectionEvent.is_simulated.is_(False)
            & DetectionEvent.source.notin_(['LEGACY', 'BROWSER', 'TAB_SWITCH', 'TEST_SIMULATOR'])
            & active_student_alert())


def warning_count(db, attempt_id):
    browser = db.scalar(select(func.count()).select_from(ViolationLog).where(_browser_filter(attempt_id))) or 0
    ai = db.scalar(select(func.coalesce(func.sum(DetectionEvent.occurrence_count), 0)).where(
        _ai_filter(attempt_id))) or 0
    return int(browser+ai)


def latest_lock(db, attempt_id):
    # An earlier, already reopened lock cannot authorize a later termination.
    latest = db.scalar(select(AuditLog).where(AuditLog.entity_type == 'attempt',
        AuditLog.entity_id == attempt_id, AuditLog.action.in_(['attempt_locked', 'attempt_reopened']))
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(1))
    return latest if latest and latest.action == 'attempt_locked' else None


def _counted_reasons(db, attempt_id):
    """Use the same predicates as enforcement. An AI aggregate has no per-hit timestamps."""
    from sqlalchemy.orm import aliased
    receipt, event = aliased(ProctorEventReceipt), aliased(DetectionEvent)
    browser = (select(ViolationLog.type, ViolationLog.occurred_at, event.id, event.event_type)
        .select_from(ViolationLog)
        .outerjoin(receipt, (receipt.attempt_id == ViolationLog.attempt_id)
                   & (receipt.provider == 'browser_signals') & (receipt.external_id == ViolationLog.id))
        .outerjoin(event, (event.id == receipt.event_id) & (event.attempt_id == ViolationLog.attempt_id)
                   & event.is_simulated.is_(False))
        .where(_browser_filter(attempt_id)).order_by(ViolationLog.occurred_at, ViolationLog.id))
    reasons = []
    for kind, stamp, event_id, event_type in db.execute(browser):
        reasons.append({'event_id': str(event_id) if event_id else None,
                        'event_type': event_type or kind.value, 'count': 1,
                        'first_seen': utc(stamp).isoformat(), 'last_seen': utc(stamp).isoformat()})
    ai = select(DetectionEvent.id, DetectionEvent.event_type, DetectionEvent.occurrence_count,
                DetectionEvent.occurred_at, DetectionEvent.first_seen, DetectionEvent.last_seen
                ).where(_ai_filter(attempt_id)).order_by(DetectionEvent.occurred_at, DetectionEvent.id)
    for event_id, kind, count, stamp, first, last in db.execute(ai):
        reasons.append({'event_id': str(event_id), 'event_type': kind, 'count': count,
                        'first_seen': utc(first or stamp).isoformat(), 'last_seen': utc(last or stamp).isoformat()})
    return sorted(reasons, key=lambda item: datetime.fromisoformat(item['first_seen']))


def lock_reasons(db, exam_id, attempt_id):
    """Teacher feed only, after exam_access. Never infer causes from severity or feed order."""
    terminated = db.scalar(select(ExamAttempt.id).where(ExamAttempt.id == attempt_id,
        ExamAttempt.exam_id == exam_id, ExamAttempt.status == AttemptStatus.terminated))
    lock = latest_lock(db, attempt_id) if terminated else None
    saved = (lock.metadata_json or {}) if lock else {}
    if saved.get('reason') != 'proctor_threshold':
        return None
    at = utc(lock.created_at)
    reasons = saved.get('reasons')
    source = 'snapshot'
    if reasons is None:
        source = 'reconstructed'
        # Old audits contain only totals. Do not attribute a changed decision to the original lock.
        changed = db.scalar(select(DetectionEvent.id).where(DetectionEvent.attempt_id == attempt_id,
            DetectionEvent.is_simulated.is_(False), DetectionEvent.reviewed_at > at,
            (DetectionEvent.status.in_(['DISMISSED', 'CONFIRMED'])) | (DetectionEvent.review_version > 1)).limit(1))
        reasons = [] if changed else _counted_reasons(db, attempt_id)
        if any(datetime.fromisoformat(item['last_seen']) > at for item in reasons):
            reasons = []
    if not reasons or sum(item['count'] for item in reasons) != saved.get('warning_count'):
        source, reasons = 'unavailable', []
    return {'attempt_id': str(attempt_id), 'locked_at': at.isoformat(), 'source': source,
            'threshold': saved.get('threshold'), 'warning_count': saved.get('warning_count'), 'items': reasons}


def full_deadline(db, attempt, exam):
    """When the attempt would end if the exam's end time did not cut it short."""
    deadline = utc(attempt.server_deadline_at)
    if deadline != utc(exam.end_time) or not attempt.started_at:
        return deadline
    reopened = db.scalar(select(AuditLog).where(AuditLog.entity_type == 'attempt',
        AuditLog.entity_id == attempt.id, AuditLog.action == 'attempt_reopened')
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(1))
    saved = (reopened.metadata_json or {}).get('full_deadline') if reopened else None
    full = datetime.fromisoformat(saved) if saved else utc(attempt.started_at) + timedelta(minutes=exam.duration_minutes)
    return max(deadline, full)


def enforce(db, attempt_id):
    # Same lock order as ingestion/review: attempt, then event. No frame counts.
    db.flush()
    attempt = db.scalar(select(ExamAttempt).where(ExamAttempt.id == attempt_id)
        .with_for_update().execution_options(populate_existing=True))
    exam = db.get(Exam, attempt.exam_id)
    threshold = exam.violation_auto_lock_threshold
    if attempt.status != AttemptStatus.in_progress or threshold is None:
        return False
    count = warning_count(db, attempt_id)
    if count < max(1, threshold):
        return False
    now = datetime.now(timezone.utc)
    # Keep the student's own time; reopening applies the end time valid at that moment.
    remaining = max(0., (full_deadline(db, attempt, exam)-now).total_seconds()) if attempt.server_deadline_at else 0.
    attempt.status, attempt.submitted_at = AttemptStatus.terminated, now
    audit = record_audit(db, action='attempt_locked', entity_type='attempt', entity_id=attempt.id,
        metadata={'reason': 'proctor_threshold', 'warning_count': count, 'threshold': threshold,
                  'reasons': _counted_reasons(db, attempt_id),
                  'remaining_seconds': remaining, 'original_deadline': attempt.server_deadline_at.isoformat() if attempt.server_deadline_at else None})
    audit.created_at = now
    db.flush()
    return True


def lock_info(db, attempt):
    exam = db.get(Exam, attempt.exam_id)
    count = warning_count(db, attempt.id)
    lock = latest_lock(db, attempt.id) if attempt.status == AttemptStatus.terminated else None
    threshold = exam.violation_auto_lock_threshold
    now = datetime.now(timezone.utc)
    policy_locked = bool(lock and (lock.metadata_json or {}).get('reason') == 'proctor_threshold')
    remaining = float((lock.metadata_json or {}).get('remaining_seconds', 0)) if policy_locked else 0
    within_window = (exam.status in (ExamStatus.published, ExamStatus.ongoing)
                     and not exam.deleted_at and utc(exam.start_time) <= now < utc(exam.end_time))
    below = threshold is None or count < max(1, threshold)
    return {'threshold': threshold, 'warning_count': count, 'status': attempt.status.value,
        'locked_by_policy': policy_locked, 'can_reopen': bool(policy_locked and below and within_window and remaining > 0),
        'remaining_seconds_at_lock': int(remaining),
        'reason': ('EXAM_CLOSED' if policy_locked and not within_window else
                   'NO_TIME_LEFT' if policy_locked and remaining <= 0 else
                   'REVIEW_WARNINGS' if policy_locked and not below else None)}


def reopen(db, attempt_id, user, note=None):
    from app.services.proctor_events import exam_access, fail
    initial = db.get(ExamAttempt, attempt_id)
    if not initial:
        fail(404, 'NOT_FOUND', 'Attempt not found.')
    exam_access(db, initial.exam_id, user)
    # Starting an attempt locks Exam first. Match that order so a concurrent
    # start cannot create another active attempt between our check and reopening.
    db.scalar(select(Exam).where(Exam.id == initial.exam_id).with_for_update().execution_options(populate_existing=True))
    attempt = db.scalar(select(ExamAttempt).where(ExamAttempt.id == attempt_id)
        .with_for_update().execution_options(populate_existing=True))
    if not attempt:
        fail(404, 'NOT_FOUND', 'Attempt not found.')
    exam = exam_access(db, attempt.exam_id, user)
    info = lock_info(db, attempt)
    if not info['can_reopen']:
        fail(409, 'ATTEMPT_CANNOT_REOPEN', 'Dismiss incorrect warnings below the threshold while the exam is still open.')
    if db.scalar(select(ExamAttempt.id).where(ExamAttempt.exam_id == exam.id,
            ExamAttempt.student_id == attempt.student_id, ExamAttempt.id != attempt.id,
            ExamAttempt.status == AttemptStatus.in_progress)):
        fail(409, 'ANOTHER_ATTEMPT_ACTIVE', 'The student already has another active attempt.')
    lock = latest_lock(db, attempt.id)
    now = datetime.now(timezone.utc)
    remaining = float(lock.metadata_json['remaining_seconds'])
    attempt.server_deadline_at = min(utc(exam.end_time), now+timedelta(seconds=remaining))
    attempt.status, attempt.submitted_at = AttemptStatus.in_progress, None
    session = db.scalar(select(ProctoringSession).where(ProctoringSession.attempt_id == attempt.id))
    if session:
        session.ended_at = None
    audit = record_audit(db, action='attempt_reopened', user_id=user.id, entity_type='attempt', entity_id=attempt.id,
        metadata={'lock_id': str(lock.id), 'warning_count': info['warning_count'], 'note': note,
                  'server_deadline_at': attempt.server_deadline_at.isoformat(),
                  'full_deadline': (now+timedelta(seconds=remaining)).isoformat()})
    audit.created_at = now
    db.flush()
    return attempt
