"""Opt-in transaction checks restricted to the named isolated release QA DB."""
import json
import os
import re
import select as io_select
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest import TestCase,skipUnless
from unittest.mock import patch
from uuid import UUID,uuid4
from sqlalchemy import select
from sqlalchemy.engine import make_url
from app.core.config import settings
from app.core.database import engine,SessionLocal
from app.models.entities import DetectionEvent,ExamAttempt,AttemptStatus
from app.proctoring.contracts import NormalizedProctorEvent, SafeMetadata
from app.proctoring.local_policy import local_models
from app.services import proctor_events as domain,proctor_realtime as realtime
from app.services import proctor_lifecycle  # Register commit observers for the lifecycle test.


@skipUnless(os.environ.get('PROCTOR_POSTGRES_TESTS') == '1', 'Explicit isolated PostgreSQL test only')
class PostgresProctorLockTests(TestCase):
    def test_real_postgres_count_lock_review_and_reopen_roll_back_cleanly(self):
        from app.models.entities import User, UserRole, Exam, ExamStatus, AuditLog
        from app.services import proctor_lock
        from app.proctoring.contracts import ReviewEvent
        self.assertRegex(make_url(settings.DATABASE_URL).database or '', r'^ai_procto_release_qa_[0-9a-f]{16}$')
        self.enterContext(patch.object(settings, 'PROCTOR_MODEL_ENABLED', True))
        self.enterContext(patch.object(settings, 'PROCTOR_MODELS', local_models()))
        now = datetime.now(timezone.utc)
        with SessionLocal() as db:
            try:
                teacher = User(id=uuid4(), email=f'{uuid4()}@example.test', full_name='Lock test teacher',
                    password_hash='unused-test-only', role=UserRole.teacher, is_active=True)
                student = User(id=uuid4(), email=f'{uuid4()}@example.test', full_name='Lock test student',
                    password_hash='unused-test-only', role=UserRole.student, is_active=True)
                db.add_all([teacher, student]); db.flush()
                exam = Exam(id=uuid4(), created_by=teacher.id, title='Transactional proctor lock test',
                    start_time=now-timedelta(minutes=5), end_time=now+timedelta(hours=2), duration_minutes=60,
                    status=ExamStatus.ongoing, violation_auto_lock_threshold=2)
                db.add(exam); db.flush()
                attempt = ExamAttempt(id=uuid4(), exam_id=exam.id, student_id=student.id, attempt_number=1,
                    status=AttemptStatus.in_progress, started_at=now-timedelta(minutes=1),
                    server_deadline_at=now+timedelta(hours=1), max_score=10, violation_count=0)
                db.add(attempt); db.flush()
                for index in range(2):
                    event = NormalizedProctorEvent(external_id=uuid4(), provider='local_gaze', source='FACE',
                        exam_id=exam.id, attempt_id=attempt.id, student_id=student.id, event_type='gaze_away',
                        severity='high', occurred_at=now, first_seen=now-timedelta(seconds=2), last_seen=now,
                        metadata=SafeMetadata(label='LIEC_SANG_TRAI', incident_id=uuid4()))
                    row = domain.ingest(db, event).event
                    self.assertEqual(proctor_lock.enforce(db, attempt.id), index == 1)
                self.assertEqual(attempt.status, AttemptStatus.terminated)
                self.assertEqual(proctor_lock.warning_count(db, attempt.id), 2)
                domain.review(db, row.id, teacher, ReviewEvent(status='DISMISSED', expected_version=0))
                self.assertEqual(proctor_lock.warning_count(db, attempt.id), 0)
                self.assertTrue(proctor_lock.lock_info(db, attempt)['can_reopen'])
                proctor_lock.reopen(db, attempt.id, teacher, 'Synthetic false alert review')
                self.assertEqual(attempt.status, AttemptStatus.in_progress)
                self.assertIsNone(attempt.submitted_at)
                self.assertIsNone(attempt.score)
                self.assertEqual(len(db.scalars(select(AuditLog).where(AuditLog.entity_id == attempt.id)).all()), 2)
            finally:
                db.rollback()  # No production records or persistent QA fixtures changed.


@skipUnless(os.environ.get('PROCTOR_POSTGRES_TESTS') == '1', 'Explicit isolated PostgreSQL test only')
class PostgresBaselineMigrationTests(TestCase):
    def test_migration_first_write_wins_foreign_key_and_rollback(self):
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        from sqlalchemy import text, inspect
        from sqlalchemy.orm import Session
        from app.proctoring.baseline_store import freeze_baseline, load_baseline
        self.assertRegex(make_url(settings.DATABASE_URL).database or '', r'^ai_procto_release_qa_[0-9a-f]{16}$')
        # Load the repository migration without shadowing the installed alembic package.
        import importlib.util
        path = Path(__file__).resolve().parents[1] / 'alembic/versions/0027_gaze_baseline.py'
        spec = importlib.util.spec_from_file_location('gaze_baseline_migration', path)
        migration = importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                schema = 'gaze_baseline_test_' + uuid4().hex
                connection.execute(text(f'CREATE SCHEMA "{schema}"'))
                connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
                connection.execute(text('CREATE TABLE exam_attempts (id uuid PRIMARY KEY)'))
                with Operations.context(MigrationContext.configure(connection)):
                    migration.upgrade()
                attempt_id = uuid4()
                connection.execute(text('INSERT INTO exam_attempts(id) VALUES (:id)'), {'id': attempt_id})
                snapshot = {'version': 1, 'source': 'iris_pnp', 'values': {'yaw': 5.}}
                with Session(bind=connection, join_transaction_mode='create_savepoint') as db:
                    freeze_baseline(db, attempt_id, snapshot)
                    freeze_baseline(db, attempt_id, {**snapshot, 'values': {'yaw': 30.}})
                    self.assertEqual(load_baseline(db, attempt_id), snapshot)
                    db.commit()
                connection.execute(text('DELETE FROM exam_attempts WHERE id=:id'), {'id': attempt_id})
                self.assertEqual(connection.scalar(text('SELECT count(*) FROM proctor_gaze_baselines')), 0)
                with Operations.context(MigrationContext.configure(connection)):
                    migration.downgrade()
                self.assertFalse(inspect(connection).has_table('proctor_gaze_baselines', schema=schema))
            finally:
                transaction.rollback()  # Includes the temporary schema, no existing data changed.


@skipUnless(os.environ.get('PROCTOR_POSTGRES_TESTS')=='1','Explicit isolated PostgreSQL test only')
class PostgresCommitTests(TestCase):
    def setUp(self):
        self.assertRegex(make_url(settings.DATABASE_URL).database or '',r'^ai_procto_release_qa_[0-9a-f]{16}$')
        self.fixture=json.loads((Path(__file__).resolve().parents[1]/'private/release-qa/proctor-fixture.json').read_text(encoding='utf8'))
        self.enterContext(patch.object(settings,'PROCTOR_SIMULATOR_ENABLED',True))
        self.enterContext(patch.object(settings,'ENVIRONMENT','test'))
        self.connection=engine.raw_connection();self.addCleanup(self.connection.close)
        self.driver=self.connection.driver_connection
        with self.driver.cursor() as cursor:cursor.execute('LISTEN '+realtime.CHANNEL)
        self.driver.commit()

    def notifications(self,timeout=.15):
        if io_select.select([self.driver],[],[],timeout)[0]:self.driver.poll()
        values=[json.loads(message.payload) for message in self.driver.notifies]
        self.driver.notifies.clear()
        return values

    def test_rollback_emits_nothing_commit_publishes_identifiers_and_preserves_scores(self):
        f=self.fixture
        event=NormalizedProctorEvent(external_id=uuid4(),provider='test_simulator',exam_id=f['exam_id'],attempt_id=f['attempt_id'],
            student_id=f['actors']['student']['id'],source='TEST_SIMULATOR',event_type='gaze_away',severity='high',occurred_at=datetime.now(timezone.utc))
        with SessionLocal() as db:
            attempt=db.get(ExamAttempt,UUID(f['attempt_id']))
            before=(attempt.score,attempt.risk_score,attempt.violation_count,attempt.status)
            result=domain.ingest(db,event,mode='simulator');identifier=result.event.id
            realtime.change(db,result.event,'proctor_event_created' if result.created else 'proctor_event_updated')
            self.assertEqual(self.notifications(),[])
            db.rollback();self.assertEqual(self.notifications(),[])
            result=domain.ingest(db,event,mode='simulator')
            message=realtime.change(db,result.event,'proctor_event_created' if result.created else 'proctor_event_updated')
            db.commit()
            messages=self.notifications(2)
            self.assertTrue(any(item['data']['id']==str(result.event.id) for item in messages))
            self.assertNotIn('confidence',messages[0]['data']);self.assertNotIn('student',messages[0]['data'])
            db.refresh(attempt)
            self.assertEqual((attempt.score,attempt.risk_score,attempt.violation_count,attempt.status),before)

    def test_attempt_status_observer_only_publishes_after_commit(self):
        attempt_id=UUID(self.fixture['attempt_id'])
        with SessionLocal() as db:
            attempt=db.get(ExamAttempt,attempt_id);original=attempt.status
            attempt.status=AttemptStatus.submitted;db.flush();db.rollback()
            self.assertEqual(self.notifications(),[])
            attempt=db.get(ExamAttempt,attempt_id);self.assertEqual(attempt.status,original)
            attempt.status=AttemptStatus.submitted;db.commit()
            self.assertTrue(any(item['type']=='attempt_update' and item['data']['attempt_id']==str(attempt_id) for item in self.notifications(2)))
            attempt.status=original;db.commit();self.notifications(2)

    def test_gaze_direction_aggregation_uses_postgres_json_without_overwriting_history(self):
        self.enterContext(patch.object(settings, 'PROCTOR_MODEL_ENABLED', True))
        self.enterContext(patch.object(settings, 'PROCTOR_MODELS', local_models()))
        f = self.fixture
        now = datetime.now(timezone.utc)
        def observation(label, message, seconds):
            stamp = now + timedelta(seconds=seconds)
            return NormalizedProctorEvent(external_id=uuid4(), provider='local_gaze', source='FACE',
                exam_id=f['exam_id'], attempt_id=f['attempt_id'], student_id=f['actors']['student']['id'],
                event_type='gaze_away', severity='high', occurred_at=stamp,
                first_seen=stamp-timedelta(seconds=2), last_seen=stamp, message=message,
                metadata=SafeMetadata(label=label, incident_id=uuid4()))
        with SessionLocal() as db:
            left = domain.ingest(db, observation('LIEC_SANG_TRAI', 'Liếc mắt sang trái', -8)).event
            right = domain.ingest(db, observation('LIEC_SANG_PHAI', 'Liếc mắt sang phải', -4)).event
            self.assertNotEqual(left.id, right.id)
            again = domain.ingest(db, observation('LIEC_SANG_TRAI', 'Liếc mắt sang trái', 0)).event
            self.assertEqual(again.id, left.id)
            self.assertEqual((left.occurrence_count, right.occurrence_count), (2, 1))
            self.assertEqual((left.message, right.message), ('Liếc mắt sang trái', 'Liếc mắt sang phải'))
            db.rollback()  # Disposable observations; actual PostgreSQL JSON/locking path exercised.
