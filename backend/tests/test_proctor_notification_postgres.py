"""Real PostgreSQL backfill/uniqueness checks in the isolated release QA database."""
import importlib.util
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import delete, select, text

from app.core.config import settings
from app.core.database import engine, SessionLocal
from app.models.entities import AttemptStatus, DetectionEvent, Exam, ExamAttempt, ExamStatus, Notification, User, UserRole
from app.proctoring.contracts import NormalizedProctorEvent, SafeMetadata
from app.proctoring.local_policy import local_models
from app.services import proctor_events, proctor_notifications


@skipUnless(os.environ.get('PROCTOR_POSTGRES_TESTS') == '1', 'Explicit isolated PostgreSQL test only')
class ProctorNotificationPostgresTests(TestCase):
    def setUp(self):
        self.assertRegex(engine.url.database or '', r'^ai_procto_release_qa_[0-9a-f]{16}$')

    def test_migration_keeps_all_rows_and_consolidates_only_real_ai_per_recipient(self):
        path = Path(__file__).resolve().parents[1] / 'alembic/versions/0028_proctor_inbox_groups.py'
        spec = importlib.util.spec_from_file_location('inbox_migration', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        exam, other_exam, student, teacher, admin = [uuid4() for _ in range(5)]
        with engine.connect() as connection, connection.begin() as transaction:
            schema = 'inbox_test_' + uuid4().hex
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
            connection.execute(text('''CREATE TABLE detection_events (
                id uuid PRIMARY KEY, exam_id uuid, student_id uuid, source text, is_simulated boolean,
                occurred_at timestamptz, last_seen timestamptz, severity text)'''))
            connection.execute(text('''CREATE TABLE notifications (
                id uuid PRIMARY KEY, recipient_user_id uuid, related_exam_id uuid, related_student_id uuid,
                related_proctor_event_id uuid, type text, is_read boolean, proctor_event_simulated boolean,
                created_at timestamptz, severity text)'''))
            now = datetime.now(timezone.utc)
            ids = []
            for index, (recipient, exam_id, kind, source, simulated, read, severity) in enumerate([
                (teacher, exam, 'violation_alert', 'FACE', False, False, 'critical'),
                (teacher, exam, 'violation_alert', 'OBJECT', False, True, 'medium'),
                (admin, exam, 'violation_alert', 'FACE', False, True, 'high'),
                (teacher, other_exam, 'violation_alert', 'FACE', False, True, 'medium'),
                (teacher, exam, 'violation_alert', 'BROWSER', False, True, 'medium'),
                (teacher, exam, 'violation_alert', 'TEST_SIMULATOR', True, True, 'high'),
                (teacher, exam, 'exam_summary', 'OBJECT', False, True, 'medium'),
            ]):
                event_id, notice_id = uuid4(), uuid4()
                ids.append(notice_id)
                created = now + timedelta(seconds=index)
                connection.execute(text('INSERT INTO detection_events VALUES (:id,:exam,:student,:source,:simulated,:at,:at,:severity)'),
                                   dict(id=event_id, exam=exam_id, student=student, source=source, simulated=simulated, at=created, severity=severity))
                connection.execute(text('INSERT INTO notifications VALUES (:id,:recipient,:exam,NULL,:event,:kind,:read,:simulated,:at,:severity)'),
                                   dict(id=notice_id, recipient=recipient, exam=exam_id, event=event_id, kind=kind, read=read, simulated=simulated, at=created, severity=severity))
            before = connection.execute(text('SELECT * FROM detection_events ORDER BY id')).all()
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
            rows = {row.id:row for row in connection.execute(text('SELECT * FROM notifications'))}
            self.assertEqual(set(rows), set(ids))
            self.assertEqual([row.id for row in rows.values() if row.proctor_archived], [ids[0]])
            self.assertEqual({row.id for row in rows.values() if row.proctor_updated_at}, set(ids[1:4]))
            self.assertFalse(rows[ids[1]].is_read)
            self.assertEqual(rows[ids[1]].severity, 'critical')
            self.assertEqual(rows[ids[1]].related_student_id, student)
            self.assertEqual(connection.execute(text('SELECT * FROM detection_events ORDER BY id')).all(), before)
            transaction.rollback()

    def test_concurrent_attempts_and_retries_share_one_inbox_row_per_recipient(self):
        self.enterContext(patch.object(settings, 'PROCTOR_MODEL_ENABLED', True))
        self.enterContext(patch.object(settings, 'PROCTOR_MODELS', local_models()))
        teacher, student, exam, *attempts = [uuid4() for _ in range(5)]
        now = datetime.now(timezone.utc)
        with SessionLocal.begin() as db:
            for user_id, role in ((teacher, UserRole.teacher), (student, UserRole.student)):
                db.add(User(id=user_id, email=f'{user_id}@example.test', full_name='Synthetic inbox test',
                            password_hash='unused-test-only', role=role, is_active=True))
            db.flush()
            db.add(Exam(id=exam, created_by=teacher, title='Synthetic inbox concurrency',
                        start_time=now-timedelta(minutes=5), end_time=now+timedelta(hours=1),
                        duration_minutes=60, status=ExamStatus.ongoing))
            db.flush()
            for number, attempt in enumerate(attempts, 1):
                db.add(ExamAttempt(id=attempt, exam_id=exam, student_id=student, attempt_number=number,
                    status=AttemptStatus.in_progress, started_at=now-timedelta(minutes=1),
                    server_deadline_at=now+timedelta(hours=1), max_score=10, violation_count=0))
        self.addCleanup(self.cleanup_fixture, exam, teacher, student)
        events = [NormalizedProctorEvent(external_id=uuid4(), provider='local_gaze', source='FACE',
            exam_id=exam, attempt_id=attempt, student_id=student, event_type='gaze_away', severity='high',
            occurred_at=now, first_seen=now-timedelta(seconds=2), last_seen=now,
            metadata=SafeMetadata(label='LIEC_SANG_TRAI', incident_id=uuid4())) for attempt in attempts]
        barrier = Barrier(4, timeout=8)

        def save(event):
            with SessionLocal.begin() as db:
                db.execute(text("SET LOCAL lock_timeout = '8s'"))
                barrier.wait()
                return proctor_events.ingest(db, event).duplicate

        with ThreadPoolExecutor(max_workers=4) as pool:
            duplicates = list(pool.map(save, events * 2))
        self.assertEqual(duplicates.count(True), 2)
        with SessionLocal() as db:
            rows = db.scalars(select(Notification).where(Notification.related_exam_id == exam)).all()
            self.assertEqual(len(rows), len({row.recipient_user_id for row in rows}))
            self.assertIn(teacher, {row.recipient_user_id for row in rows})
            self.assertTrue(all(not row.is_read and row.proctor_updated_at for row in rows))
            summary = proctor_notifications.summaries(db, rows)[(exam, student)]
            self.assertEqual(summary['by_type'], {'gaze_away': 2})
            self.assertEqual(len(db.scalars(select(DetectionEvent).where(DetectionEvent.exam_id == exam)).all()), 2)

    @staticmethod
    def cleanup_fixture(exam, teacher, student):
        with SessionLocal.begin() as db:
            db.execute(delete(Exam).where(Exam.id == exam))
            db.execute(delete(User).where(User.id.in_([teacher, student])))
