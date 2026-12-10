"""HTTP regression tests with explicit synthetic worker observations, never webcam proof."""
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import httpx
from PIL import Image
from sqlalchemy import select

from app.core.config import settings
from app.core.security import create_access_token
from app.main import app
from app.models.entities import DetectionEvent, Notification, ProctorEventReceipt, ProctorModelHealth, SupportConversation, UserSettings
from app.proctoring.adapters import AdapterRuntime
from app.proctoring.local_policy import local_models
from app.proctoring.baseline_store import load_baseline, freeze_baseline
from proctor_worker import main as worker
from proctor_worker.protocol import Detection, Gaze, Objects
from tests import test_teacher_results as fixtures


@asynccontextmanager
async def isolated_lifespan(_app):
    # No retention jobs, model warmup or external services in HTTP regression tests.
    yield


class LiveProctorPipelineTests(TestCase):
    def setUp(self):
        self.enterContext(patch.object(app.router, 'lifespan_context', isolated_lifespan))
        self.fixture = fixtures.TeacherResultsTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.db, self.client = self.fixture.db, self.fixture.client
        for model in (ProctorEventReceipt, ProctorModelHealth, SupportConversation, Notification, UserSettings):
            model.__table__.create(self.db.bind)
        self.fixture.exam.require_camera = True
        self.db.commit()
        self.enterContext(patch.object(settings, 'PROCTOR_MODEL_ENABLED', True))
        self.enterContext(patch.object(settings, 'PROCTOR_MODELS', local_models()))
        self.enterContext(patch.object(settings, 'PROCTOR_GAZE_CALIBRATION', False))
        self.enterContext(patch.object(settings, 'ENVIRONMENT', 'test'))
        self.enterContext(patch.object(settings, 'PROCTOR_EVIDENCE_ROOT', Path(self.enterContext(TemporaryDirectory()))))
        self.runtime = AdapterRuntime()
        self.enterContext(patch('app.api.v1.proctor_alerts.runtime', self.runtime))
        self.base = f'/api/v1/proctoring/sessions/{self.fixture.progress.id}'
        self.headers = self.fixture.headers(self.fixture.active)
        image = BytesIO()
        Image.new('RGB', (8, 8)).save(image, format='JPEG')
        self.image = image.getvalue()
        self.stamp = datetime.now(timezone.utc)
        owner = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return owner.stamp

        self.enterContext(patch('app.api.v1.proctor_alerts.datetime', Clock))

    def capabilities(self):
        return self.client.get(self.base + '/input-capabilities', headers=self.headers)

    def test_repeated_short_iris_glances_reach_db_student_teacher_and_keep_yolo(self):
        self.install_worker(phone=True,face=True,eye_features=True)
        self.iris_source=True; self.book=True
        self.start()
        for ms in range(0,3200,200): self.frame(ms)
        baseline=self.runtime.gaze_baseline(self.fixture.progress.id)
        ms=3200
        with self.client.websocket_connect('/api/v1/proctoring/ws') as socket:
            socket.send_json({'type':'auth','token':create_access_token(str(self.fixture.teacher.id),'teacher')})
            self.assertEqual(socket.receive_json()['type'],'ready')
            for _ in range(3):
                self.eye_h=-.6
                for _ in range(8):
                    self.assertEqual(self.frame(ms).status_code,200); ms+=200
                self.eye_h=0
                for _ in range(6):
                    self.assertEqual(self.frame(ms).status_code,200); ms+=200
            socket.send_text('ping'); messages=[]
            while True:
                message=socket.receive_json()
                if message['type']=='ping': break
                messages.append(message)
        rows=list(self.db.scalars(select(DetectionEvent)))
        self.assertEqual({r.event_type for r in rows},{'object_phone','object_book','gaze_repeated'})
        pattern=next(r for r in rows if r.event_type=='gaze_repeated')
        self.assertEqual(pattern.severity.value,'medium')
        self.assertEqual(pattern.metadata_json['gaze_window']['glance_count'],3)
        self.assertEqual(pattern.metadata_json['gaze_window']['reason'],'repeated_direction')
        self.assertIn('liếc mắt sang trái',pattern.message)
        samples = pattern.evidence_json['snapshots']
        self.assertGreaterEqual(len(samples), 3)
        self.assertTrue(all(sample['directions'] for sample in samples))
        self.assertTrue(all(datetime.fromisoformat(sample['timestamp']) < pattern.occurred_at.replace(tzinfo=timezone.utc) for sample in samples))
        self.assertTrue(any(m.get('data',{}).get('id')==str(pattern.id) for m in messages))
        warnings=self.client.get(self.base+'/warnings',headers=self.headers).json()['data']
        self.assertEqual(next(w for w in warnings if w['event_type']=='gaze_repeated')['direction_label'],pattern.message)
        feed=self.client.get(f'/api/v1/proctoring/exams/{self.fixture.exam.id}/events',
                             headers=self.fixture.headers(self.fixture.teacher)).json()['data']
        self.assertEqual(next(e for e in feed if e['id']==str(pattern.id))['severity'],'medium')
        for _ in range(55): self.frame(ms); ms+=200
        self.db.refresh(pattern)
        self.assertEqual(pattern.occurrence_count,1)
        self.assertEqual(len(list(self.db.scalars(select(DetectionEvent)))),3)
        self.assertEqual(self.runtime.gaze_baseline(self.fixture.progress.id),baseline)

    def test_frozen_baseline_survives_timeout_input_stop_and_new_runtime(self):
        self.install_worker(phone=True, face=True, eye_features=True)
        self.iris_source = True
        self.start()
        for ms in range(0,3200,200):
            response=self.frame(ms)
            self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['data']['gaze_calibration']['status'],'READY')
        snapshot=load_baseline(self.db,self.fixture.progress.id)
        self.assertIsNotNone(snapshot)
        self.mode='gaze_timeout'
        self.assertEqual(self.frame(3400).json()['data']['gaze_calibration']['status'],'UNAVAILABLE')
        self.mode='ok'; self.eye_h=-.7
        for ms in range(3600,6600,200): self.frame(ms)
        self.assertEqual(load_baseline(self.db,self.fixture.progress.id),snapshot)
        self.assertEqual(self.runtime.calibration_progress(self.fixture.progress.id)['status'],'READY')
        self.assertEqual(self.client.delete(self.base+'/input',headers=self.headers).status_code,200)
        self.runtime=AdapterRuntime()
        self.enterContext(patch('app.api.v1.proctor_alerts.runtime',self.runtime))
        self.assertEqual(self.capabilities().json()['data']['gaze_calibration']['status'],'READY')
        self.eye_h=.7
        for ms in range(6800,9800,200): self.frame(ms)
        labels=[row.metadata_json.get('label') for row in self.db.scalars(select(DetectionEvent)).all()]
        self.assertIn('LIEC_SANG_TRAI',labels)
        self.assertIn('LIEC_SANG_PHAI',labels)
        self.assertEqual(load_baseline(self.db,self.fixture.progress.id),snapshot)
        self.assertEqual(self.runtime.gaze_baseline(self.fixture.progress.id),snapshot)
        # Stored numerical coordinates do not leak from the generic session endpoint.
        body=self.client.get(self.base,headers=self.headers).json()
        self.assertNotIn('values_json',str(body))
        self.assertNotIn('gaze_baseline',str(body))

    def test_ai_frame_saves_all_evidence_before_threshold_lock_and_acknowledges_student(self):
        self.fixture.exam.violation_auto_lock_threshold = 1; self.db.commit()
        self.install_worker(phone=True, face=True, eye_features=True); self.book=True
        self.start()
        locked = False
        for ms in range(0, 2400, 200):
            response = self.frame(ms)
            self.assertEqual(response.status_code, 200, response.text)
            if response.json()['data'].get('attempt_status') == 'terminated':
                locked = True; break
        self.assertTrue(locked)
        rows = list(self.db.scalars(select(DetectionEvent)))
        self.assertEqual({row.event_type for row in rows}, {'object_phone', 'object_book'})
        for row in rows:
            self.assertTrue(row.evidence_json['snapshots'])
            self.assertTrue(row.evidence_json['snapshots'][0]['bounding_boxes'])
            image = self.client.get(f'/api/v1/proctoring/events/{row.id}/evidence', headers=self.fixture.headers(self.fixture.teacher))
            self.assertEqual(image.status_code, 200)
        self.assertEqual(self.frame(2600).status_code, 409)

    def test_failed_event_commit_removes_new_evidence_files(self):
        self.install_worker(phone=True, face=True, eye_features=True); self.start()
        for ms in range(0, 800, 200): self.frame(ms)
        with self.assertLogs('app.api', level='ERROR'), patch.object(self.db, 'commit', side_effect=RuntimeError('Synthetic commit failure')):
            with self.assertRaises(RuntimeError): self.frame(800)
        self.assertEqual(list(settings.PROCTOR_EVIDENCE_ROOT.glob('*.jpg')), [])
        self.assertEqual(list(self.db.scalars(select(DetectionEvent))), [])

    def test_baseline_first_write_wins_and_is_scoped_to_attempt(self):
        from app.proctoring.local_worker import LocalWorkerAdapter
        self.install_worker(phone=False,face=True,eye_features=True)
        self.start()
        for ms in range(0,3200,200): self.frame(ms)
        snapshot=load_baseline(self.db,self.fixture.progress.id)
        changed={**snapshot,'values':{**snapshot['values'],'yaw':15.}}
        freeze_baseline(self.db,self.fixture.progress.id,changed)
        self.db.commit()
        self.assertEqual(load_baseline(self.db,self.fixture.progress.id),snapshot)
        self.assertIsNone(load_baseline(self.db,self.fixture.submitted.id))
        adapter=LocalWorkerAdapter('gaze')
        adapter.restore_baseline(snapshot)
        self.assertEqual(adapter.baseline_snapshot(),snapshot)

    def test_production_calibration_timeout_and_recovery_emit_only_public_status(self):
        self.install_worker(phone=True,face=True,eye_features=True)
        self.iris_source = True
        self.start(); self.eye_h=.7
        for ms in range(0,16200,200): response=self.frame(ms)
        data=response.json()['data']
        self.assertEqual(data['gaze_calibration']['status'],'NEEDS_NEUTRAL')
        self.assertEqual(set(data),{'processed','gaze_calibration'})
        self.eye_h=0
        for ms in range(16200,19800,200): response=self.frame(ms)
        self.assertEqual(response.json()['data']['gaze_calibration']['status'],'READY')
        rows=list(self.db.scalars(select(DetectionEvent)).all())
        self.assertEqual([row.event_type for row in rows],['object_phone'])

    def start(self):
        self.assertEqual(self.client.post(self.base, headers=self.headers).status_code, 200)

    def frame(self, milliseconds=0):
        original = self.stamp
        self.stamp = self.start_time + timedelta(milliseconds=milliseconds)
        try:
            return self.client.post(self.base + '/frame', headers=self.headers,
                files={'frame': ('camera.jpg', self.image, 'image/jpeg')})
        finally:
            self.stamp = original

    def install_worker(self, *, phone=True, face=False, eye_features=False):
        """Real /infer route and auth, with test-only model results and ASGI transport."""
        self.start_time = self.stamp
        self.mode = 'ok'
        self.requests = []
        self.phone, self.face = phone, face
        self.eye_features, self.eye_h, self.eye_v = eye_features, 0.0, 0.0
        self.iris_source = False
        self.phone_confidence = .81
        self.book = False
        self.yaw = self.pitch = self.roll = 0.0
        self.tracking_valid = True
        self.blink = False
        owner = self

        class Detector:
            async def detect(self, data):
                detections = [Detection(class_id=2, class_name='cell phone',
                    confidence=owner.phone_confidence, bbox=(.1, .2, .8, .9))] if owner.phone else []
                if owner.book:
                    detections.append(Detection(class_id=1, class_name='book', confidence=.8, bbox=(.1,.2,.8,.9)))
                return Objects(status='OK', detections=detections)

        def gaze(_tracker, _data):
            measurements = {'yaw': 0 if owner.eye_features else -30, 'pitch': 0, 'roll': 0, 'gaze_ratio': .5}
            if owner.eye_features:
                measurements.update(eye_h=owner.eye_h, eye_v=owner.eye_v, blink=owner.blink,
                    yaw=owner.yaw, pitch=owner.pitch, roll=owner.roll, tracking_valid=owner.tracking_valid)
                if owner.iris_source:
                    measurements.update(measurement_source='iris_pnp', iris_left_x=owner.eye_h+.02,
                        iris_right_x=owner.eye_h-.02, iris_left_y=owner.eye_v-.01, iris_right_y=owner.eye_v+.01)
            return Gaze(status='OK', face_detected=owner.face,
                raw_status='BINH_THUONG' if owner.eye_features else 'QUAY_SANG_TRAI' if owner.face else 'KHONG_THAY_MAT',
                **(measurements if owner.face else {}))

        credential = 'test-only-worker-credential-' + uuid4().hex
        self.enterContext(patch.object(worker.app.state, 'key', credential, create=True))
        self.enterContext(patch.object(worker.app.state, 'busy', False, create=True))
        self.enterContext(patch.object(worker.app.state, 'yolo', Detector(), create=True))
        self.enterContext(patch.object(worker.app.state, 'gaze', object(), create=True))
        self.enterContext(patch.object(worker, 'gaze_infer', gaze))
        self.enterContext(patch('app.proctoring.local_worker.KEY_FILE')).read_text.return_value = credential
        asgi = httpx.ASGITransport(app=worker.app)

        async def transport(request):
            self.requests.append(request)
            if self.mode == 'gaze_timeout' and request.url.params['module'] == 'gaze':
                raise httpx.ReadTimeout('Synthetic gaze timeout', request=request)
            if self.mode == 'timeout':
                raise httpx.ReadTimeout('Test-only failure', request=request)
            if self.mode == 'unavailable':
                return httpx.Response(200, json={request.url.params['module']: {'status': 'UNAVAILABLE'}, 'timings_ms': {}})
            if self.mode == 'invalid':
                return httpx.Response(200, json={'invalid': True})
            if self.mode == 'http_error':
                return httpx.Response(500)
            if self.mode == 'unauthorized':
                request.headers['X-Proctor-Worker-Key'] = 'invalid-test-key'
            return await asgi.handle_async_request(request)

        client = httpx.AsyncClient
        def connect(**kwargs):
            return client(**kwargs, transport=httpx.MockTransport(transport))
        self.enterContext(patch('app.proctoring.local_worker.httpx.AsyncClient', connect))
        self.addCleanup(lambda: self.client.delete(self.base + '/input', headers=self.headers))

    def test_capabilities_enable_both_profiles_without_direction_calibration(self):
        response = self.capabilities()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['data'], {'enabled': True, 'frame_interval_ms': 200,
            'gaze_calibration_enabled': False, 'gaze_calibration': {
                'status': 'COLLECTING', 'valid_frames': 0, 'required_frames': 15}})
        for flag in ('PROCTOR_MODEL_ENABLED',):
            with patch.object(settings, flag, False):
                data = self.capabilities().json()['data']
                self.assertFalse(data['enabled'])
                self.assertIsNone(data['frame_interval_ms'])

    def test_frames_reach_protected_worker_persist_both_alerts_and_notify_teacher(self):
        self.install_worker()
        self.start()
        with self.client.websocket_connect('/api/v1/proctoring/ws') as socket:
            socket.send_json({'type': 'auth', 'token': create_access_token(str(self.fixture.teacher.id), 'teacher')})
            self.assertEqual(socket.receive_json()['type'], 'ready')
            for tick in range(0, 2401, 100):
                response = self.frame(tick)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.json()['data']['processed'])
                self.assertEqual(set(response.json()['data']['gaze_calibration']),
                                 {'status', 'valid_frames', 'required_frames'})
                if tick < 600:
                    self.assertEqual(len(self.db.scalars(select(DetectionEvent)).all()), 0)
                elif tick < 2000:
                    self.assertEqual({row.event_type for row in self.db.scalars(select(DetectionEvent))}, {'object_phone'})
            socket.send_text('ping')
            messages = []
            while True:
                message = socket.receive_json()
                if message['type'] == 'ping':
                    break
                messages.append(message)
        rows = self.db.scalars(select(DetectionEvent)).all()
        self.assertEqual({row.event_type for row in rows}, {'object_phone', 'face_not_detected'})
        self.assertEqual({row.event_type: row.severity.value for row in rows}, {'object_phone': 'high', 'face_not_detected': 'low'})
        self.assertEqual(len(rows), 2)  # Sustained observations stay inside cooldown.
        self.assertTrue(all(not row.is_simulated for row in rows))
        self.assertEqual({message['data']['id'] for message in messages if message['type'] == 'proctor_event_created'}, {str(row.id) for row in rows})
        # High-confidence phones are HIGH; low absence signals still reach the feed.
        self.assertEqual(len(self.db.scalars(select(Notification)).all()), 2)
        self.assertEqual({r.url.params['module'] for r in self.requests}, {'object_detection', 'gaze'})
        self.assertTrue(all(r.url.host == '127.0.0.1' and r.url.port == 8765 for r in self.requests))
        self.assertTrue(all(r.content == self.image for r in self.requests))
        warnings = self.client.get(self.base + '/warnings', headers=self.headers).json()['data']
        self.assertEqual({item['id'] for item in warnings}, {str(row.id) for row in rows})
        self.assertEqual({item['event_type'] for item in warnings}, {'object_phone', 'face_not_detected'})
        self.assertTrue(all(set(item) == {'id', 'event_type', 'occurred_at', 'occurrence_count', 'type_occurrence_count'} for item in warnings))

    def test_calibrated_eye_left_and_up_trigger_student_and_teacher_alerts(self):
        # Worker HTTP auth, per-attempt baseline, temporal policy, DB and
        # warnings are real. Only gaze measurements are mocked, not a webcam.
        self.install_worker(phone=False, face=True, eye_features=True)
        self.start()
        for tick in range(0, 3100, 100):
            self.assertEqual(self.frame(tick).status_code, 200)
        self.assertFalse(self.db.scalars(select(DetectionEvent)).all())
        self.eye_h = -.8
        for tick in range(3100, 6200, 100):
            self.assertEqual(self.frame(tick).status_code, 200)
        event = self.db.scalar(select(DetectionEvent).where(DetectionEvent.event_type == 'gaze_away'))
        self.assertIsNotNone(event)
        self.assertEqual(event.severity.value, 'high')
        self.assertEqual(event.occurrence_count, 1)
        self.eye_h = 0.0
        for tick in range(6200, 7100, 100):
            self.frame(tick)
        self.eye_v = .8
        for tick in range(7100, 10300, 100):
            self.assertEqual(self.frame(tick).status_code, 200)
        self.assertEqual(self.db.get(DetectionEvent, event.id).occurrence_count, 1)
        self.assertEqual(self.db.get(DetectionEvent, event.id).message, 'Liếc mắt sang trái')
        rows = list(self.db.scalars(select(DetectionEvent)))
        self.assertEqual({row.message for row in rows}, {'Liếc mắt sang trái', 'Nhìn lên trên'})
        self.assertEqual(len(rows), 2)
        warnings = self.client.get(self.base + '/warnings', headers=self.headers).json()['data']
        self.assertEqual(len(warnings), 2)
        self.assertEqual({w['direction_label'] for w in warnings}, {'Liếc mắt sang trái', 'Nhìn lên trên'})
        self.assertEqual((warnings[0]['event_type'], warnings[0]['type_occurrence_count']), ('gaze_away', 2))
        feed = self.client.get(f'/api/v1/proctoring/exams/{self.fixture.exam.id}/events',
                               headers=self.fixture.headers(self.fixture.teacher)).json()['data']
        self.assertEqual((feed[0]['event_type'], feed[0]['type_occurrence_count']), ('gaze_away', 2))
        self.assertFalse(any(row.event_type.startswith('object_') for row in self.db.scalars(select(DetectionEvent))))

    def test_phone_and_calibrated_eye_direction_are_independent_and_both_reach_student(self):
        # Regression: a student holding a phone while looking away must trigger
        # BOTH old YOLO object_phone and new gaze_away, never just gaze.
        self.install_worker(phone=True, face=True, eye_features=True)
        self.start()
        for tick in range(0, 3100, 100):
            self.assertEqual(self.frame(tick).status_code, 200)
        # The phone continues to be detected during eye neutral calibration.
        phone = self.db.scalar(select(DetectionEvent).where(DetectionEvent.event_type == 'object_phone'))
        self.assertIsNotNone(phone)
        self.assertEqual(phone.severity.value, 'high')
        self.assertEqual(phone.occurrence_count, 1)
        self.eye_h = -.8
        for tick in range(3100, 6500, 100):
            self.assertEqual(self.frame(tick).status_code, 200)
        rows = list(self.db.scalars(select(DetectionEvent)))
        self.assertEqual({row.event_type for row in rows}, {'object_phone', 'gaze_away'})
        self.assertEqual({row.event_type: row.severity.value for row in rows},
                         {'object_phone': 'high', 'gaze_away': 'high'})
        gaze = next(row for row in rows if row.event_type == 'gaze_away')
        self.assertEqual(gaze.message, 'Liếc mắt sang trái')
        self.assertEqual(gaze.metadata_json.get('label'), 'LIEC_SANG_TRAI')
        # Object detection should not be renamed or counted again merely
        # because a simultaneous gaze violation occurred.
        self.assertEqual(self.db.get(DetectionEvent, phone.id).occurrence_count, 1)
        warnings = self.client.get(self.base + '/warnings', headers=self.headers)
        self.assertEqual(warnings.status_code, 200)
        data = {row['event_type']: row for row in warnings.json()['data']}
        self.assertEqual(set(data), {'object_phone', 'gaze_away'})
        self.assertNotIn('direction_label', data['object_phone'])
        self.assertEqual(data['gaze_away']['direction_label'], 'Liếc mắt sang trái')
        feed = self.client.get(f'/api/v1/proctoring/exams/{self.fixture.exam.id}/events',
                               headers=self.fixture.headers(self.fixture.teacher))
        self.assertEqual(feed.status_code, 200)
        self.assertEqual({row['event_type'] for row in feed.json()['data']},
                         {'object_phone', 'gaze_away'})

    def test_low_confidence_phone_stays_medium_and_later_high_updates_same_record(self):
        self.install_worker()
        self.phone_confidence = .31
        self.start()
        for tick in range(0, 701, 100):
            self.assertEqual(self.frame(tick).status_code, 200)
        phone = self.db.scalar(select(DetectionEvent).where(DetectionEvent.event_type == 'object_phone'))
        self.assertIsNotNone(phone)
        self.assertEqual(phone.severity.value, 'medium')
        original_id = phone.id
        self.phone_confidence = .88
        # HIGH must be surfaced even inside the normal 15-second cooldown,
        # while a repeated MEDIUM event must not cause another notification.
        for tick in range(800, 1301, 100):
            self.assertEqual(self.frame(tick).status_code, 200)
        phone = self.db.scalar(select(DetectionEvent).where(DetectionEvent.event_type == 'object_phone'))
        self.assertEqual(phone.id, original_id)
        self.assertEqual(phone.severity.value, 'high')
        self.assertEqual(phone.occurrence_count, 1)  # Same episode, stronger confidence.
        notification = self.db.scalar(select(Notification).where(
            Notification.related_proctor_event_id == original_id))
        self.assertEqual(notification.severity, 'high')
        self.assertFalse(notification.is_read)
        event_url = f'/api/v1/proctoring/exams/{self.fixture.exam.id}/events'
        teacher = self.fixture.headers(self.fixture.teacher)
        feed = self.client.get(event_url, headers=teacher)
        self.assertEqual(feed.status_code, 200, feed.text)
        self.assertEqual(feed.json()['meta']['summary']['high_priority'], 1)
        self.assertEqual(feed.json()['data'][0]['severity'], 'high')
        filtered = self.client.get(event_url, params={'priority': True}, headers=teacher)
        self.assertEqual(filtered.status_code, 200, filtered.text)
        self.assertEqual([event['id'] for event in filtered.json()['data']], [str(original_id)])

    def test_phone_reappears_after_removal_and_updates_teacher_and_student_count(self):
        self.install_worker(phone=True, face=True)
        self.start()
        for tick in range(0, 701, 100):
            self.assertEqual(self.frame(tick).status_code, 200)
        phone = self.db.scalar(select(DetectionEvent).where(DetectionEvent.event_type == 'object_phone'))
        self.assertIsNotNone(phone)
        first_id = phone.id
        self.assertEqual(phone.occurrence_count, 1)

        # Keeping the phone in frame does not create a fresh incident per tick.
        for tick in range(800, 2401, 100):
            self.assertEqual(self.frame(tick).status_code, 200)
        self.assertEqual(self.db.get(DetectionEvent, first_id).occurrence_count, 1)
        self.phone = False
        for tick in range(2500, 3301, 100):
            self.assertEqual(self.frame(tick).status_code, 200)
        self.phone = True
        for tick in range(3400, 4201, 100):
            self.assertEqual(self.frame(tick).status_code, 200)

        phone = self.db.get(DetectionEvent, first_id)
        self.assertEqual(phone.occurrence_count, 2)
        self.assertEqual(phone.severity.value, 'high')
        self.assertEqual(len(list(self.db.scalars(select(DetectionEvent).where(
            DetectionEvent.event_type == 'object_phone')))), 1)
        warnings = self.client.get(self.base + '/warnings', headers=self.headers)
        self.assertEqual(warnings.status_code, 200, warnings.text)
        record = next(item for item in warnings.json()['data'] if item['event_type'] == 'object_phone')
        self.assertEqual(record['id'], str(first_id))
        self.assertEqual(record['occurrence_count'], 2)
        self.assertEqual(record['type_occurrence_count'], 2)
        feed = self.client.get(f'/api/v1/proctoring/exams/{self.fixture.exam.id}/events',
            headers=self.fixture.headers(self.fixture.teacher))
        self.assertEqual(feed.status_code, 200, feed.text)
        teacher_record = next(item for item in feed.json()['data'] if item['event_type'] == 'object_phone')
        self.assertEqual(teacher_record['occurrence_count'], 2)
        self.assertEqual(teacher_record['type_occurrence_count'], 2)

    def test_new_phone_incident_after_teacher_dismissal_is_not_suppressed(self):
        self.install_worker(phone=True, face=True)
        self.start()
        for tick in range(0, 701, 100):
            self.frame(tick)
        phone = self.db.scalar(select(DetectionEvent).where(DetectionEvent.event_type == 'object_phone'))
        self.assertIsNotNone(phone)
        first_id = phone.id
        phone.status = 'DISMISSED'
        self.db.commit()
        self.phone = False
        for tick in range(800, 1601, 100):
            self.frame(tick)
        self.phone = True
        for tick in range(1700, 2501, 100):
            self.frame(tick)
        recorded = list(self.db.scalars(select(DetectionEvent).where(
            DetectionEvent.event_type == 'object_phone')))
        self.assertEqual(len(recorded), 2)
        self.assertEqual({row.status for row in recorded}, {'DISMISSED', 'NEW'})
        self.assertEqual(sum(row.occurrence_count for row in recorded), 2)
        warnings = self.client.get(self.base + '/warnings', headers=self.headers).json()['data']
        self.assertEqual([item['id'] for item in warnings if item['event_type'] == 'object_phone'],
                         [str(next(row.id for row in recorded if row.status == 'NEW'))])
        self.assertEqual(next(item['type_occurrence_count'] for item in warnings
                              if item['event_type'] == 'object_phone'), 2)
        self.assertEqual(self.db.get(DetectionEvent, first_id).status, 'DISMISSED')

    def test_student_warnings_are_owner_only_and_exclude_dismissed_simulated_and_browser_events(self):
        self.install_worker()
        self.start()
        for tick in range(0, 2401, 100):
            self.frame(tick)
        path = self.base + '/warnings'
        self.assertEqual(self.client.get(path).status_code, 401)
        for actor in (self.fixture.teacher, self.fixture.student):
            self.assertEqual(self.client.get(path, headers=self.fixture.headers(actor)).status_code, 403)
        rows = self.db.scalars(select(DetectionEvent)).all()
        self.assertEqual(len(rows), 2)
        rows[0].status = 'DISMISSED'
        rows[1].is_simulated = True
        self.db.commit()
        self.assertEqual(self.client.get(path, headers=self.headers).json()['data'], [])
        rows[0].status = 'NEW'
        rows[0].provider = 'browser_signals'
        self.db.commit()
        self.assertEqual(self.client.get(path, headers=self.headers).json()['data'], [])
        from app.models.entities import AttemptStatus
        self.fixture.progress.status = AttemptStatus.submitted
        self.db.commit()
        self.assertEqual(self.client.get(path, headers=self.headers).status_code, 409)

    def test_missing_camera_session_is_recoverable_and_frame_auth_is_required(self):
        self.install_worker(phone=False, face=True)
        response = self.frame()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['error']['code'], 'CAMERA_SESSION_REQUIRED')
        self.assertFalse(self.requests)
        self.start()
        self.assertTrue(self.frame().json()['data']['processed'])
        self.assertEqual(self.client.post(self.base + '/frame', files={'frame': ('camera.jpg', self.image, 'image/jpeg')}).status_code, 401)
        self.assertEqual(self.client.post(self.base + '/frame', headers=self.fixture.headers(), files={'frame': ('camera.jpg', self.image, 'image/jpeg')}).status_code, 403)

    def test_worker_failures_acknowledge_unavailable_and_never_create_alerts(self):
        self.install_worker()
        self.start()
        for mode in ('timeout', 'unavailable', 'invalid', 'http_error', 'unauthorized'):
            with self.subTest(mode=mode):
                self.mode = mode
                response = self.frame()
                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.json()['data']['processed'])
                self.assertEqual(response.json()['data']['gaze_calibration']['status'], 'UNAVAILABLE')
                self.assertFalse(self.db.scalars(select(DetectionEvent)).all())
                self.assertFalse(self.runtime.sessions)
        self.mode = 'ok'
        self.assertTrue(self.frame().json()['data']['processed'])

    def test_failure_breaks_absence_continuity_and_sustained_direction_becomes_high(self):
        self.install_worker(phone=False)
        self.start()
        for tick in (0, 500, 1000):
            self.assertTrue(self.frame(tick).json()['data']['processed'])
        self.mode = 'unavailable'
        self.assertFalse(self.frame(1500).json()['data']['processed'])
        self.mode = 'ok'
        for tick in (2000, 2500, 3000, 3500):
            self.assertTrue(self.frame(tick).json()['data']['processed'])
            self.assertFalse(self.db.scalars(select(DetectionEvent)).all())
        self.frame(4000)
        self.assertEqual([row.event_type for row in self.db.scalars(select(DetectionEvent))], ['face_not_detected'])
        self.face = self.eye_features = True
        for tick in range(4500, 8001, 200):
            self.frame(tick)
        self.yaw = -30
        for tick in range(8200, 12201, 200):
            self.frame(tick)
        self.assertEqual({row.event_type: row.severity.value for row in self.db.scalars(select(DetectionEvent))},
                         {'face_not_detected': 'low', 'head_turned': 'high'})

    def test_opt_in_diagnostics_contain_only_ephemeral_trace_and_safe_measurements(self):
        import json
        self.install_worker(phone=False, face=True)
        self.start()
        with patch.object(settings, 'PROCTOR_DIAGNOSTICS', False), self.assertNoLogs('proctor.pipeline', level='INFO'):
            self.capabilities()
            self.assertTrue(self.frame().json()['data']['processed'])
        with patch.object(settings, 'PROCTOR_DIAGNOSTICS', True), self.assertLogs('proctor.pipeline', level='INFO') as captured:
            self.assertTrue(self.capabilities().json()['data']['diagnostics_enabled'])
            self.assertTrue(self.frame(300).json()['data']['processed'])
        entries = [json.loads(line.split('proctor_pipeline ', 1)[1]) for line in captured.output]
        self.assertTrue({'capabilities', 'frame_received', 'worker_request', 'worker_response', 'worker_observation', 'temporal_policy', 'frame_committed', 'frame_ack'} <= {entry['stage'] for entry in entries})
        text = '\n'.join(captured.output)
        for private in (str(self.fixture.active.id), str(self.fixture.progress.id), self.fixture.active.email,
                        self.headers['Authorization'], self.image.hex()):
            self.assertNotIn(private, text)
        traces = {entry['trace'] for entry in entries if entry.get('trace')}
        self.assertEqual(len(traces), 1)
        self.assertTrue(all(request.headers.get('X-Proctor-Trace') in traces for request in self.requests[-2:]))

    def test_phone_and_book_never_invent_gaze_during_neutral_or_invalid_pose(self):
        self.install_worker(phone=True, face=True, eye_features=True)
        self.book = True
        self.start()
        for tick in range(0, 4200, 200):
            self.assertTrue(self.frame(tick).json()['data']['processed'])
        self.pitch, self.tracking_valid = 45, False  # Simulated partial-face occlusion.
        for tick in range(4200, 8000, 200):
            self.assertTrue(self.frame(tick).json()['data']['processed'])
        rows = list(self.db.scalars(select(DetectionEvent)))
        self.assertEqual({row.event_type for row in rows}, {'object_phone', 'object_book'})
        self.assertTrue(all(row.occurrence_count == 1 for row in rows))
        warnings = self.client.get(self.base + '/warnings', headers=self.headers).json()['data']
        self.assertEqual({w['event_type'] for w in warnings}, {'object_phone', 'object_book'})

    def test_phone_alone_and_neutral_eyes_produce_only_phone(self):
        self.assert_neutral_object_only(phone=True)

    def test_book_alone_and_neutral_eyes_produce_only_book(self):
        self.assert_neutral_object_only(phone=False)

    def assert_neutral_object_only(self, *, phone):
        self.install_worker(phone=phone, face=True, eye_features=True)
        self.book = not phone
        self.start()
        for tick in range(0, 6400, 200):
            self.assertTrue(self.frame(tick).json()['data']['processed'])
        expected = 'object_phone' if phone else 'object_book'
        self.assertEqual(list(self.db.scalars(select(DetectionEvent.event_type))), [expected])
        warnings = self.client.get(self.base + '/warnings', headers=self.headers).json()['data']
        self.assertEqual([w['event_type'] for w in warnings], [expected])

    def test_downward_eyes_then_true_head_up_keep_separate_exact_directions(self):
        self.install_worker(phone=False, face=True, eye_features=True)
        self.start()
        for tick in range(0, 3200, 200): self.frame(tick)
        self.eye_v, self.pitch = -.4, 6  # Eye/head compensation must not cancel downward eyes.
        for tick in range(3200, 7400, 200): self.frame(tick)
        self.eye_v, self.pitch = 0, 22
        for tick in range(7400, 11600, 200): self.frame(tick)
        rows = list(self.db.scalars(select(DetectionEvent)))
        self.assertEqual({row.message for row in rows}, {'Nhìn xuống dưới', 'Ngẩng đầu lên'})
        for row in rows:
            self.assertGreaterEqual(row.duration_ms, 2000)
            self.assertEqual(row.occurrence_count, 1)
        feed = self.client.get(f'/api/v1/proctoring/exams/{self.fixture.exam.id}/events',
                              headers=self.fixture.headers(self.fixture.teacher)).json()['data']
        self.assertEqual({r['message'] for r in feed}, {row.message for row in rows})

    def test_consecutive_left_right_directions_persist_and_reach_both_apis(self):
        self.install_worker(phone=False, face=True, eye_features=True)
        self.start()
        for tick in range(0, 3200, 200): self.frame(tick)
        self.eye_h = -.65
        for tick in range(3200, 7400, 200): self.frame(tick)
        self.eye_h = .65
        for tick in range(7400, 11600, 200): self.frame(tick)
        warnings = self.client.get(self.base + '/warnings', headers=self.headers).json()['data']
        self.assertEqual({w['direction_label'] for w in warnings}, {'Liếc mắt sang trái', 'Liếc mắt sang phải'})
        self.assertTrue(all(w['type_occurrence_count'] == 2 and w['occurrence_count'] == 1 for w in warnings))
        feed = self.client.get(f'/api/v1/proctoring/exams/{self.fixture.exam.id}/events',
                              headers=self.fixture.headers(self.fixture.teacher)).json()['data']
        self.assertEqual({r['message'] for r in feed}, {w['direction_label'] for w in warnings})

    def test_gaze_timeout_keeps_phone_and_book_transport_and_persistence(self):
        self.install_worker(phone=True, face=True, eye_features=True)
        self.book = True
        self.mode = 'gaze_timeout'
        self.start()
        for tick in range(0, 1500, 300):
            self.assertTrue(self.frame(tick).json()['data']['processed'])
        self.assertEqual(set(self.db.scalars(select(DetectionEvent.event_type))), {'object_phone', 'object_book'})
        self.assertEqual(self.db.get(ProctorModelHealth, 'local_yolo').status, 'ACTIVE')
        self.assertEqual(self.db.get(ProctorModelHealth, 'local_gaze').status, 'DEGRADED')
