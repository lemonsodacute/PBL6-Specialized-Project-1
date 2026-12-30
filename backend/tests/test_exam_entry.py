"""HTTP/DB gate tests. Synthetic embeddings exercise authorization, not biometric accuracy."""
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import os
import re
from unittest import TestCase, skipUnless
from unittest.mock import MagicMock, patch
from io import BytesIO
from PIL import Image
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_user
from app.api.v1 import attempts, identity
from app.core.config import settings
from app.core.database import get_db
from app.main import app
from app.models.base import Base
from app.models.entities import Exam, ExamAssignment, ExamAttempt, IdentityVerification, StudentCardReference, StudentFaceEmbedding, User, UserRole
from app.services import exam_entry
from app.proctoring import entry_gaze
from app.proctoring.baseline_store import load_baseline
from app.proctoring.local_worker import LocalWorkerAdapter
from app.proctoring.local_policy import local_models
from proctor_worker.protocol import Gaze
from app.services.face_recognition import face_error


@compiles(JSONB, 'sqlite')
@compiles(INET, 'sqlite')
def compile_types(_type, _compiler, **_kwargs):
    return 'TEXT'


@asynccontextmanager
async def isolated_lifespan(_app):
    yield  # Never start application workers against the configured real database.


def ready_window(yaw=0):
    window = entry_gaze._Window()
    stamp = datetime.now(timezone.utc)
    sample = Gaze(status='OK', face_detected=True, yaw=yaw, pitch=0, roll=0,
                  eye_h=0, eye_v=0, blink=False, raw_status='BINH_THUONG')
    for i in range(16):
        window.adapter.direction_predictions(sample, stamp + timedelta(milliseconds=200*i))
    window.snapshot = window.adapter.baseline_snapshot()
    return window


class ExamEntryTests(TestCase):
    def setUp(self):
        self.enterContext(patch.object(settings, 'PROCTOR_MODEL_ENABLED', True))
        self.enterContext(patch.object(settings, 'PROCTOR_MODELS', local_models()))
        self.engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
        self.addCleanup(self.engine.dispose)
        @event.listens_for(self.engine, 'connect')
        def configure(connection, _):
            connection.create_function('gen_random_uuid', 0, lambda: uuid4().hex)
            connection.create_function('num_nonnulls', -1, lambda *items: sum(item is not None for item in items))
        Base.metadata.create_all(self.engine)
        self.db = self.enterContext(Session(self.engine, expire_on_commit=False))
        self.now = datetime.now(timezone.utc)
        self.user = User(id=uuid4(), email=f'{uuid4()}@example.com', full_name='Synthetic Student', password_hash='unused', role=UserRole.student,
            is_active=True, student_code='001TEST', identity_profile_status='VERIFIED', identity_profile_version=1,
            identity_verified_at=self.now, student_card_status='VERIFIED')
        self.db.add(self.user); self.db.flush()
        self.reference = StudentCardReference(id=uuid4(), student_id=self.user.id, identity_profile_version=1, status='ACTIVE', created_at=self.now-timedelta(hours=1))
        self.db.add(self.reference); self.db.flush()
        self.db.add(StudentFaceEmbedding(student_id=self.user.id, reference_version=self.reference.id, embedding=b'\0' * 512,
            model_name='sface', model_version='2021dec', preprocessing_version='yunet-sface-v1', embedding_dimension=128))
        self.exam = Exam(id=uuid4(), created_by=self.user.id, title='Entry gate test', status='published', start_time=self.now-timedelta(hours=1),
            end_time=self.now+timedelta(hours=1), duration_minutes=30, max_attempts=3, require_camera=True, require_mic=True)
        self.db.add(self.exam); self.db.flush()
        self.db.add(ExamAssignment(exam_id=self.exam.id, student_id=self.user.id)); self.db.commit()
        self.actor = self.user
        self.enterContext(patch.dict(app.dependency_overrides, {get_db: lambda: self.db, get_current_user: lambda: self.actor}))
        self.enterContext(patch.object(identity, 'get_face_embedding', return_value='reference-A'))
        self.face = MagicMock()
        self.face.extract_embedding.side_effect = lambda content: content
        self.face.compare_embeddings.side_effect = lambda probe, template: .9 if probe.startswith(b'A') else .1
        self.enterContext(patch.object(identity, 'get_face_engine', return_value=self.face))
        self.enterContext(patch.object(attempts, '_serialize_attempt', side_effect=lambda db, row, user: {'id': str(row.id), 'status': row.status.value}))
        self.enterContext(patch.object(app.router, 'lifespan_context', isolated_lifespan))
        self.client = self.enterContext(TestClient(app))

    def verify(self, frame=b'A-final', *, final=True):
        return self.client.post(f'/api/v1/identity/exams/{self.exam.id}/' + ('verify-entry' if final else 'verify'),
            data={'consent': 'true'}, files={'image': ('live.jpg', frame, 'image/jpeg')})

    def start(self, verification_id=None, **extra):
        payload = {'exam_id': str(self.exam.id), **extra}
        if verification_id: payload['entry_verification_id'] = str(verification_id)
        return self.client.post('/api/v1/attempts', json=payload)

    def count_attempts(self):
        return self.db.scalar(select(func.count()).select_from(ExamAttempt))

    def calibrate(self, proof, yaw=0):
        window = ready_window(yaw)
        self.assertIsNotNone(window.snapshot)
        entry_gaze._windows[UUID(proof)] = window
        self.addCleanup(entry_gaze._windows.pop, UUID(proof), None)

    def test_out_of_window_blocks_both_face_checks_before_inference_and_start(self):
        for shift, message in [(1, 'Chưa đến giờ thi'), (-2, 'Đề thi đã đóng')]:
            self.exam.start_time = self.now + timedelta(hours=shift)
            self.exam.end_time = self.exam.start_time + timedelta(hours=1)
            self.db.commit()
            for response in (self.verify(final=False), self.verify(), self.start()):
                self.assertEqual(response.status_code, 403, response.text)
                error = response.json()['error']
                self.assertEqual(error['code'], 'EXAM_NOT_AVAILABLE')
                self.assertIn(message, error['message'])
                self.assertIn('giờ Việt Nam', error['message'])
        self.face.extract_embedding.assert_not_called()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(IdentityVerification)), 0)
        self.assertEqual(self.count_attempts(), 0)

    def test_entry_window_includes_open_but_excludes_close(self):
        self.assertIsNone(exam_entry.entry_window_message(self.exam, self.exam.start_time))
        self.assertIn('đã đóng', exam_entry.entry_window_message(self.exam, self.exam.end_time))

    def test_camera_calibration_cannot_be_disabled_by_form_or_legacy_proof(self):
        for choice in (None, 'false'):
            data = {'consent': 'true'}
            if choice:
                data['prepare_gaze'] = choice
            result = self.client.post(f'/api/v1/identity/exams/{self.exam.id}/verify-entry', data=data,
                files={'image': ('live.jpg', f'A-{choice}'.encode(), 'image/jpeg')}).json()['data']
            self.assertTrue(result['prepare_gaze'])
            row = self.db.get(IdentityVerification, UUID(result['id']))
            row.liveness_json = {k: v for k, v in row.liveness_json.items() if k != 'prepare_gaze'}
            self.db.commit()
            rejected = self.start(result['id'])
            self.assertEqual(rejected.status_code, 409)
            self.assertEqual(rejected.json()['error']['code'], 'GAZE_NOT_READY')
            self.assertEqual(self.count_attempts(), 0)

    def test_camera_requires_available_gaze_provider(self):
        with patch.object(settings, 'PROCTOR_MODEL_ENABLED', False):
            result = self.verify()
            self.assertEqual(result.status_code, 503)
            self.assertEqual(result.json()['error']['code'], 'GAZE_UNAVAILABLE')
            self.assertEqual(self.count_attempts(), 0)

    def prepare_gaze(self):
        result = self.client.post(f'/api/v1/identity/exams/{self.exam.id}/verify-entry',
            data={'consent': 'true', 'prepare_gaze': 'true'}, files={'image': ('live.jpg', b'A-final', 'image/jpeg')})
        self.assertTrue(result.json()['data']['prepare_gaze'])
        return result.json()['data']['id']

    def test_pre_entry_neutral_is_bound_to_proof_and_precedes_clock(self):
        proof = self.prepare_gaze()
        path = f'/api/v1/proctoring/entry/{proof}/gaze/frame'
        image = BytesIO()
        # Exercise the camera transport limit with a real payload above 16 KiB.
        Image.effect_noise((320, 240), 80).save(image, format='JPEG', quality=90)
        self.assertGreater(len(image.getvalue()), 16384)
        files = {'frame': ('camera.jpg', image.getvalue(), 'image/jpeg')}
        self.assertEqual(self.start(proof).status_code, 409)
        self.assertEqual(self.count_attempts(), 0)
        self.assertEqual(self.client.post(path, files={'frame': ('bad.jpg', b'bad', 'image/jpeg')}).status_code, 422)
        stamp = datetime.now(timezone.utc)
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return stamp
        self.enterContext(patch('app.api.v1.proctor_alerts.datetime', Clock))
        self.enterContext(patch('app.services.exam_entry.datetime', Clock))
        self.enterContext(patch.object(LocalWorkerAdapter, 'start'))
        read = self.enterContext(patch.object(LocalWorkerAdapter, 'read_observation'))
        read.return_value = Gaze(status='OK', face_detected=True, yaw=32, pitch=0, roll=0,
            eye_h=.02, eye_v=.01, blink=False, gaze_ratio=.5, raw_status='BINH_THUONG')
        self.assertEqual(self.client.post(path, files=files).json()['data']['valid_frames'], 0)
        read.return_value = read.return_value.model_copy(update={'yaw': 5})
        for i in range(16):
            stamp += timedelta(milliseconds=200)
            response = self.client.post(path, files=files)
            self.assertEqual(response.status_code, 200, response.text)
            progress = response.json()['data']
            self.assertEqual(set(progress), {'status', 'valid_frames', 'required_frames'})
            self.assertEqual(progress['status'], 'READY' if i == 15 else 'COLLECTING')
        self.assertEqual(self.count_attempts(), 0)
        started = self.start(proof)
        self.assertEqual(started.status_code, 200, started.text)
        attempt = self.db.get(ExamAttempt, UUID(started.json()['data']['id']))
        self.assertEqual(attempt.started_at.replace(tzinfo=timezone.utc), stamp)
        self.assertEqual(load_baseline(self.db, attempt.id)['values']['yaw'], 5)
        self.assertEqual(self.client.post(path, files=files).status_code, 403)
        self.assertEqual(self.start(proof).status_code, 403)

    def test_entry_gaze_rejects_wrong_student_or_expired_proof(self):
        proof = self.prepare_gaze()
        path = f'/api/v1/proctoring/entry/{proof}/gaze/frame'
        files = {'frame': ('camera.jpg', b'invalid', 'image/jpeg')}
        self.actor = User(id=uuid4(), role=UserRole.student, is_active=True)
        self.assertEqual(self.client.post(path, files=files).status_code, 403)
        self.actor = self.user
        row = self.db.get(IdentityVerification, UUID(proof))
        row.liveness_json = {**row.liveness_json, 'frame_received_at': (self.now - timedelta(minutes=1)).isoformat()}
        self.db.commit()
        self.assertEqual(self.client.post(path, files=files).status_code, 403)
        self.assertEqual(self.count_attempts(), 0)

    def test_old_generic_success_and_direct_api_are_blocked(self):
        proof = self.verify(b'A-initial', final=False).json()['data']
        for identifier in (None, proof['id'], uuid4()):
            response = self.start(identifier)
            self.assertEqual(response.status_code, 403, response.text)
            self.assertEqual(self.count_attempts(), 0)
        alias = self.client.post('/api/v1/attempts/start', json={'exam_id': str(self.exam.id)})
        self.assertEqual(alias.status_code, 403)

    def test_student_a_then_student_b_cannot_start_or_start_timer(self):
        self.assertTrue(self.verify(b'A-initial', final=False).json()['data']['verified'])
        swapped = self.verify(b'B-live')
        self.assertEqual(swapped.status_code, 200, swapped.text)
        self.assertFalse(swapped.json()['data']['verified'])
        self.assertEqual(swapped.json()['data']['message'], exam_entry.ENTRY_MISMATCH)
        self.assertEqual(self.start(swapped.json()['data']['id']).status_code, 403)
        self.assertEqual(self.count_attempts(), 0)

    def test_current_student_starts_once_and_proof_is_consumed(self):
        self.verify(b'A-initial', final=False)
        proof = self.verify().json()['data']
        self.assertEqual(proof['threshold'], .363)
        self.calibrate(proof['id'])
        response = self.start(proof['id'])
        self.assertEqual(response.status_code, 200, response.text)
        row = self.db.scalar(select(ExamAttempt))
        self.assertIsNotNone(row.started_at)
        self.assertEqual((row.server_deadline_at-row.started_at).total_seconds(), 1800)
        stored = self.db.get(IdentityVerification, UUID(proof['id']))
        self.assertTrue(stored.liveness_json['consumed_at'])
        self.assertEqual(self.start(proof['id']).status_code, 403)
        self.assertEqual(self.count_attempts(), 1)

    def test_expired_future_wrong_owner_exam_version_profile_and_consumed_proofs_fail(self):
        for mutation in ('expired', 'future', 'owner', 'exam', 'reference', 'profile', 'consumed'):
            with self.subTest(mutation=mutation):
                proof = self.verify(f'A-{mutation}'.encode()).json()['data']
                row = self.db.get(IdentityVerification, UUID(proof['id']))
                meta = dict(row.liveness_json)
                if mutation == 'expired': meta['frame_received_at'] = (self.now-timedelta(seconds=21)).isoformat()
                if mutation == 'future': row.created_at = self.now+timedelta(minutes=1)
                if mutation == 'owner': row.student_id = uuid4()
                if mutation == 'exam': row.exam_id = uuid4()
                if mutation == 'reference': row.reference_version = uuid4()
                if mutation == 'profile': meta['profile_version'] = 99
                if mutation == 'consumed': meta['consumed_at'] = self.now.isoformat()
                row.liveness_json = meta
                self.db.commit()
                self.assertEqual(self.start(proof['id']).status_code, 403)
                self.assertEqual(self.count_attempts(), 0)

    def test_reference_changes_during_inference_never_issue_a_proof(self):
        def changed(_):
            self.reference.status = 'SUPERSEDED'
            self.db.commit()
            return b'A-live'
        self.face.extract_embedding.side_effect = changed
        response = self.verify()
        self.assertIn(response.status_code, (409, 422))
        self.assertEqual(self.db.scalar(select(func.count()).select_from(IdentityVerification)), 0)
        self.assertEqual(self.count_attempts(), 0)

    def test_no_face_and_multiple_faces_block_with_exact_safe_messages(self):
        for code in ('NO_FACE_DETECTED', 'MULTIPLE_FACES_DETECTED'):
            with self.subTest(code=code):
                self.face.extract_embedding.side_effect = face_error(code, 'Internal detector details')
                response = self.verify()
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json()['error']['message'], exam_entry.ENTRY_FACE_ERRORS[code])
                self.assertEqual(self.start().status_code, 403)
                self.assertEqual(self.count_attempts(), 0)

    def test_three_frame_ephemeral_identity_and_replay(self):
        import numpy as np
        from app.services.face_recognition import compare_embeddings
        from app.models.entities import IdentityVerification
        primary, other = np.eye(128, dtype=np.float32)[:2]
        identity.get_face_embedding.return_value = primary
        self.face.extract_embedding.side_effect = lambda frame: primary if frame.startswith(b'A') else other
        self.face.compare_embeddings.side_effect = compare_embeddings
        self.face.extract_burst_sample.side_effect = lambda frame: (self.face.extract_embedding(frame), 0.)

        def send(*frames, final=True):
            path = 'verify-entry' if final else 'verify'
            files = [('extra' if i else 'image', ('live.jpg', frame, 'image/jpeg')) for i, frame in enumerate(frames)]
            return self.client.post(f'/api/v1/identity/exams/{self.exam.id}/{path}', data={'consent':'true'}, files=files)

        def error(*frames):
            response = send(*frames)
            self.assertGreaterEqual(response.status_code, 400)
            return response.json()['error']['code']

        self.assertEqual(error(b'A1', b'A2'), 'INVALID_BURST')
        self.assertEqual(error(b'A1', b'A1', b'A2'), 'FRESH_FRAME_REQUIRED')
        self.assertEqual(error(b'A1', b'B2', b'A3'), 'UNSTABLE_CAPTURE')
        self.assertFalse(send(b'B1', b'B2', b'B3').json()['data']['verified'])
        self.assertTrue(send(b'A1', b'A2', b'A3', final=False).json()['data']['verified'])
        self.assertEqual(error(b'A3'), 'FRESH_FRAME_REQUIRED')
        self.assertEqual(error(b'A4', b'A2', b'A6'), 'FRESH_FRAME_REQUIRED')
        result = send(b'A4', b'A5', b'A6').json()['data']
        self.assertTrue(result['verified'])
        self.assertTrue(result['prepare_gaze'])
        self.assertEqual(result['threshold'], identity.match_threshold())
        for row in self.db.scalars(select(IdentityVerification)):
            self.assertIsNone(row.image_path)
            self.assertLessEqual(set(row.liveness_json), {'checked', 'frame_sha256', 'frame2_sha256',
                'frame3_sha256', 'profile_version', 'purpose', 'frame_received_at', 'prepare_gaze'})
        self.assertEqual(len(list(self.db.scalars(select(StudentFaceEmbedding)))), 1)
        self.assertEqual(self.db.scalar(select(StudentFaceEmbedding)).embedding, b'\0' * 512)

    def test_reusing_initial_or_previous_frame_is_rejected(self):
        self.verify(b'A-initial', final=False)
        self.assertEqual(self.verify(b'A-initial').json()['error']['code'], 'FRESH_FRAME_REQUIRED')
        self.assertEqual(self.count_attempts(), 0)

    def test_model_failure_and_changed_reference_fail_closed(self):
        self.face.extract_embedding.side_effect = face_error('MODEL_ERROR', 'Unavailable', 503)
        self.assertEqual(self.verify().status_code, 503)
        self.assertEqual(self.start().status_code, 403)
        self.assertEqual(self.count_attempts(), 0)

    def test_resume_requires_fresh_proof_and_keeps_original_deadline(self):
        proof = self.verify().json()['data']['id']
        self.calibrate(proof, 4)
        attempt_id = self.start(proof).json()['data']['id']
        row = self.db.get(ExamAttempt, UUID(attempt_id))
        deadline = row.server_deadline_at
        self.assertEqual(self.start().status_code, 403)
        proof = self.verify(b'A-resume').json()['data']['id']
        self.assertEqual(self.start(proof, resume_attempt_id=attempt_id).status_code, 409)
        self.calibrate(proof, 7)
        resumed = self.start(proof, resume_attempt_id=attempt_id)
        self.assertEqual(load_baseline(self.db, UUID(attempt_id))['values']['yaw'], 4)
        self.assertEqual(resumed.status_code, 200, resumed.text)
        self.assertEqual(resumed.json()['data']['id'], attempt_id)
        self.assertEqual(row.server_deadline_at, deadline)
        self.assertEqual(self.count_attempts(), 1)

    def test_latest_failed_recheck_invalidates_an_earlier_unused_proof(self):
        proof = self.verify().json()['data']['id']
        self.verify(b'B-swap')
        self.assertEqual(self.start(proof).status_code, 403)

    def test_expired_previous_attempt_is_finalized_before_consuming_new_entry_proof(self):
        proof = self.verify().json()['data']['id']
        self.calibrate(proof)
        first_id = UUID(self.start(proof).json()['data']['id'])
        first = self.db.get(ExamAttempt, first_id)
        first.server_deadline_at = self.now - timedelta(seconds=1)
        self.db.commit()
        proof = self.verify(b'A-next-attempt').json()['data']['id']
        self.calibrate(proof)
        response = self.start(proof)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotEqual(response.json()['data']['id'], str(first_id))
        self.assertEqual(first.status.value, 'auto_submitted')
        self.assertEqual(self.count_attempts(), 2)
        self.assertTrue(self.db.get(IdentityVerification, UUID(proof)).liveness_json['consumed_at'])

    def test_exam_without_camera_keeps_existing_entry_behavior(self):
        self.exam.require_camera = False
        self.db.commit()
        self.assertEqual(self.start().status_code, 200)

    def test_non_student_cannot_verify_or_start(self):
        self.actor = User(id=uuid4(), role=UserRole.teacher, is_active=True)
        self.assertEqual(self.verify().status_code, 403)
        self.assertEqual(self.start().status_code, 403)


@skipUnless(os.environ.get('EXAM_ENTRY_TEST_POSTGRES') == '1', 'Requires isolated PostgreSQL test database')
class EntryConcurrencyTests(TestCase):
    def test_one_proof_cannot_be_consumed_by_concurrent_transactions(self):
        control = create_engine(settings.DATABASE_URL, isolation_level='AUTOCOMMIT', hide_parameters=True)
        name = f'proctoowl_entry_test_{uuid4().hex}'
        engine = None
        try:
            with control.connect() as connection:
                connection.execute(text(f'CREATE DATABASE "{name}"'))
            engine = create_engine(control.url.set(database=name), hide_parameters=True)
            Base.metadata.create_all(engine)
            with Session(engine, expire_on_commit=False) as db:
                now = datetime.now(timezone.utc)
                user = User(id=uuid4(), full_name='Test', email=f'{uuid4()}@example.com', password_hash='unused', role=UserRole.student,
                    student_code='TEST', is_active=True, identity_profile_status='VERIFIED', identity_profile_version=1,
                    identity_verified_at=now, student_card_status='VERIFIED')
                db.add(user); db.flush()
                ref = StudentCardReference(id=uuid4(), student_id=user.id, identity_profile_version=1, status='ACTIVE', created_at=now-timedelta(hours=1))
                db.add(ref); db.flush()
                db.add(StudentFaceEmbedding(student_id=user.id, reference_version=ref.id, embedding=b'\0' * 512, model_name='sface', model_version='2021dec', preprocessing_version='yunet-sface-v1', embedding_dimension=128))
                exam = Exam(id=uuid4(), title='Test', status='published', created_by=user.id, start_time=now, end_time=now+timedelta(hours=1), duration_minutes=30)
                db.add(exam); db.flush()
                verification = IdentityVerification(id=uuid4(), student_id=user.id, exam_id=exam.id, reference_version=ref.id, status='verified', created_at=now,
                    liveness_json={'purpose': exam_entry.ENTRY_PURPOSE, 'frame_received_at': now.isoformat(), 'profile_version': 1})
                db.add(verification); db.commit()
                user_id, exam_id, proof_id = user.id, exam.id, verification.id
            def consume(_):
                from fastapi import HTTPException
                with Session(engine) as db:
                    try:
                        db.scalar(select(Exam).where(Exam.id == exam_id).with_for_update())
                        exam_entry.consume_entry_verification(db, db.get(User, user_id), exam_id, proof_id)
                        db.commit()
                        return 'accepted'
                    except HTTPException as error:
                        db.rollback()
                        return error.status_code
            with patch.dict(entry_gaze._windows, {proof_id: ready_window()}), ThreadPoolExecutor(max_workers=2) as executor:
                outcomes = list(executor.map(consume, range(2)))
            self.assertCountEqual(outcomes, ['accepted', 403])
        finally:
            if engine: engine.dispose()
            if not re.fullmatch(r'proctoowl_entry_test_[0-9a-f]{32}', name): raise RuntimeError('Unexpected test database')
            with control.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            control.dispose()
