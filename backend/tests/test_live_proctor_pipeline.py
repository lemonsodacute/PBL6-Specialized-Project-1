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
from app.models.entities import DetectionEvent, Notification, ProctorEventReceipt, ProctorModelHealth, ReviewRequest, SupportConversation, UserSettings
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
        for model in (ProctorEventReceipt, ProctorModelHealth, SupportConversation, Notification, UserSettings, ReviewRequest):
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
        # The 400 ms budget is real time: a busy CI machine would drop fixture frames.
        self.enterContext(patch('app.proctoring.adapters.LOCAL_GAZE_FRAME_BUDGET_SECONDS', 5))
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

    def test_preview_is_opt_in_includes_non_alert_classes_and_clears_on_empty_frame(self):
        self.install_worker(phone=False, face=True, eye_features=True)
        self.start()
        # Distinct regions: a book and phone held in front of one person,
        # a laptop at the side, and two wearable devices.
        self.person_box = None
        regions = [(.1,.05,.74,.99), (.18,.54,.42,.9), (.53,.46,.66,.76),
                   (.78,.42,.98,.77), (.31,.16,.35,.25), (.26,.47,.32,.53)]
        self.extra_objects = [Detection(class_id=i, class_name=label, confidence=.83, bbox=regions[i])
            for i, label in enumerate(('person', 'book', 'cell phone', 'laptop', 'headphone', 'smartwatch'))]
        def preview():
            self.stamp += timedelta(milliseconds=300)
            result = self.client.post(self.base + '/frame', headers=self.headers, data={'preview':'true'},
                files={'frame': ('camera.jpg', self.image, 'image/jpeg')})
            return result.json()['data']['preview']
        self.assertNotIn('preview', self.frame().json()['data'])
        overlay = preview()
        self.assertCountEqual(overlay['boxes'], [{'class_id': i, 'bbox': list(regions[i])} for i in range(6)])
        self.extra_objects = []
        self.assertEqual(preview()['boxes'], [])
        for _ in range(16):
            overlay = preview()
        self.assertEqual((overlay['head'], overlay['eyes']), ('HEAD_NEUTRAL', 'GAZE_CENTER'))
        self.yaw = -23
        for _ in range(4):
            overlay = preview()
        self.assertEqual(overlay['head'], 'HEAD_LEFT')
        self.assertEqual(overlay['boxes'], [])

    def test_unfiltered_preview_is_local_only_and_separate_from_phone_policy(self):
        self.install_worker(phone=True, face=True, eye_features=True)
        self.phone_box = (.84, .05, 1., .49)
        self.start()
        for environment in ['development', 'production']:
            self.stamp += timedelta(milliseconds=350)
            with patch.object(settings, 'ENVIRONMENT', environment):
                result = self.client.post(self.base + '/frame', headers=self.headers, data={'preview':'true'},
                    files={'frame': ('camera.jpg', self.image, 'image/jpeg')})
            overlay = result.json()['data']['preview']
            self.assertNotIn(2, [box['class_id'] for box in overlay['boxes']])
            if environment == 'development':
                self.assertIn({'class_id': 2, 'bbox': list(self.phone_box)}, overlay['raw_boxes'])
            else:
                self.assertNotIn('raw_boxes', overlay)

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
            for _ in range(6):
                self.eye_h=-.6
                for _ in range(5):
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
        self.assertEqual(pattern.metadata_json['gaze_window']['glance_count'],6)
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
        restored = self.capabilities().json()['data']['gaze_calibration']
        self.assertEqual(restored['status'], 'READY')
        self.assertEqual(restored['valid_frames'], restored['required_frames'])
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

    def test_held_phone_and_book_lock_at_the_threshold_without_confirmation(self):
        self.fixture.exam.violation_auto_lock_threshold = 2; self.db.commit()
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
        result = self.client.patch(f'/api/v1/proctoring/events/{rows[0].id}/review', headers=self.fixture.headers(self.fixture.teacher),
            json={'status': 'DISMISSED', 'expected_version': 0})
        lock = result.json()['data']['attempt_lock']
        self.assertEqual((lock['locked_by_policy'], lock['warning_count'], lock['can_reopen']), (True, 1, True))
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
        self.phone_box = (.32, .45, .42, .73)
        self.person_box = (.12, .08, .72, 1.)
        self.extra_objects = []
        self.book = False
        self.yaw = self.pitch = self.roll = 0.0
        self.tracking_valid = True
        self.blink = False
        owner = self

        class Detector:
            async def detect(self, data):
                detections = [Detection(class_id=2, class_name='cell phone',
                    confidence=owner.phone_confidence, bbox=owner.phone_box)] if owner.phone else []
                if owner.book:
                    detections.append(Detection(class_id=1, class_name='book', confidence=.8, bbox=(.44,.65,.69,.91)))
                if owner.person_box:
                    detections.append(Detection(class_id=0, class_name='person', confidence=.92, bbox=owner.person_box))
                return Objects(status='OK', detections=detections + owner.extra_objects)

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

    def test_screening_can_be_disabled_without_turning_off_server_checks(self):
        with patch.object(settings, 'PROCTOR_CLIENT_SCREENING', False):
            data = self.capabilities().json()['data']
            self.assertTrue(data['enabled'])
            self.assertNotIn('client_screening', data)
        with patch.object(settings, 'PROCTOR_MODELS', {'local_yolo': local_models()['local_yolo']}):
            data = self.capabilities().json()['data']
            self.assertEqual(data['client_screening'], {'version': 1, 'objects': True, 'gaze': False})

    def test_capabilities_enable_both_profiles_without_direction_calibration(self):
        response = self.capabilities()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['data'], {'enabled': True, 'frame_interval_ms': 200,
            'client_screening': {'version': 1, 'objects': True, 'gaze': True},
            'gaze_calibration_enabled': False, 'gaze_calibration': {
                'status': 'COLLECTING', 'valid_frames': 0, 'required_frames': 15}})
        for flag in ('PROCTOR_MODEL_ENABLED',):
            with patch.object(settings, flag, False):
                data = self.capabilities().json()['data']
                self.assertFalse(data['enabled'])
                self.assertIsNone(data['frame_interval_ms'])

    def test_camera_writes_each_health_row_once_in_consistent_order(self):
        from app.services import proctor_events
        self.install_worker()
        self.start()
        with patch.object(proctor_events, 'touch_health', wraps=proctor_events.touch_health) as health:
            for tick in range(0, 2401, 300):
                health.reset_mock()
                response = self.frame(tick)
                self.assertEqual(response.status_code, 200)
                providers = [call.args[1] for call in health.call_args_list]
                self.assertEqual(providers, ['local_gaze', 'local_yolo'])
        kinds = {event.event_type for event in self.db.scalars(select(DetectionEvent))}
        self.assertIn('object_phone', kinds)
        self.assertIn('face_not_detected', kinds)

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
                if tick < 900:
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
        for item in warnings:
            fields = {'id', 'event_type', 'occurred_at', 'occurrence_count', 'type_occurrence_count'}
            if item['event_type'] == 'object_phone':
                fields.add('suspected')
                self.assertTrue(item['suspected'])
            self.assertEqual(set(item), fields)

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

    def test_weak_phone_is_suppressed_and_sustained_strong_phone_can_warn(self):
        self.install_worker(face=True, eye_features=True)
        self.phone_confidence = .31
        self.start()
        for tick in range(0, 701, 100):
            self.assertEqual(self.frame(tick).status_code, 200)
        phone = self.db.scalar(select(DetectionEvent).where(DetectionEvent.event_type == 'object_phone'))
        self.assertIsNone(phone)
        self.phone_confidence = .88
        # HIGH must be surfaced even inside the normal 15-second cooldown,
        # while a repeated MEDIUM event must not cause another notification.
        for tick in range(800, 2101, 100):
            self.assertEqual(self.frame(tick).status_code, 200)
        phone = self.db.scalar(select(DetectionEvent).where(DetectionEvent.event_type == 'object_phone'))
        original_id = phone.id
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
        for tick in range(0, 1001, 100):
            self.assertEqual(self.frame(tick).status_code, 200)
        phone = self.db.scalar(select(DetectionEvent).where(DetectionEvent.event_type == 'object_phone'))
        self.assertIsNotNone(phone)
        first_id = phone.id
        self.assertEqual(phone.occurrence_count, 1)

        # Keeping the phone in frame does not create a fresh incident per tick.
        for tick in range(1100, 2401, 100):
            self.assertEqual(self.frame(tick).status_code, 200)
        self.assertEqual(self.db.get(DetectionEvent, first_id).occurrence_count, 1)
        self.phone = False
        for tick in range(2500, 3301, 100):
            self.assertEqual(self.frame(tick).status_code, 200)
        self.phone = True
        for tick in range(3400, 4701, 100):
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
        for tick in range(0, 1001, 100):
            self.frame(tick)
        phone = self.db.scalar(select(DetectionEvent).where(DetectionEvent.event_type == 'object_phone'))
        self.assertIsNotNone(phone)
        first_id = phone.id
        phone.status = 'DISMISSED'
        self.db.commit()
        self.phone = False
        for tick in range(1100, 1901, 100):
            self.frame(tick)
        self.phone = True
        for tick in range(2000, 3401, 100):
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
                              if item['event_type'] == 'object_phone'), 1)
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
            self.assertGreaterEqual(row.duration_ms, 1000 if row.event_type == 'gaze_away' else 2000)
            self.assertEqual(row.occurrence_count, 1)
        feed = self.client.get(f'/api/v1/proctoring/exams/{self.fixture.exam.id}/events',
                              headers=self.fixture.headers(self.fixture.teacher)).json()['data']
        self.assertEqual({r['message'] for r in feed}, {row.message for row in rows})

    def test_object_thresholds_by_type(self):
        from app.services.proctor_lock import warning_count
        self.install_worker(phone=False, face=True, eye_features=True)
        self.fixture.exam.violation_auto_lock_threshold = None
        self.db.commit()
        self.start()
        for offset, confidence in [(0, .249), (1800, .25), (3600, .40)]:
            self.extra_objects = [
                Detection(class_id=i, class_name=label, confidence=confidence, bbox=box)
                for i, label, box in [
                    (1, 'book', (.16, .42, .33, .64)),
                    (2, 'cell phone', (.35, .45, .44, .64)),
                    (3, 'laptop', (.18, .68, .56, .96)),
                    (4, 'headphone', (.15, .22, .19, .29)),
                    (5, 'smartwatch', (.51, .44, .59, .53)),
                ]]
            for tick in range(offset, offset + 1500, 300):
                self.assertEqual(self.frame(tick).status_code, 200)
            warnings = self.client.get(self.base+'/warnings', headers=self.headers).json()['data']
            expected = {'object_phone', 'object_book', 'object_smartwatch'} if offset else set()
            if confidence >= .40:
                expected.add('object_laptop')
            self.assertTrue(all(w['type_occurrence_count'] == 1 for w in warnings))
            self.assertEqual({w['event_type'] for w in warnings}, expected)
        self.assertEqual(warning_count(self.db, self.db.scalar(select(DetectionEvent.attempt_id))), 4)

    def test_eye_reminders_count_once_per_id(self):
        self.install_worker(phone=False, face=True, eye_features=True)
        self.fixture.exam.violation_auto_lock_threshold = None
        self.db.commit()
        self.start()
        for count, kind in enumerate(('GAZE_LEFT', 'GAZE_RIGHT', 'GAZE_UP', 'GAZE_DOWN', 'EYES_UNCLEAR', 'HEAD_DOWN'), 1):
            body = {'kind': kind, 'external_id': str(uuid4())}
            for _ in range(2):
                response = self.client.post(self.base+'/reminders', headers=self.headers, json=body)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()['data']['warning_count'], count)

    def test_screening_retry_model_and_mixed_threshold(self):
        from app.models.entities import ExamProctor
        ExamProctor.__table__.create(self.db.bind)
        self.install_worker(phone=True, face=True, eye_features=True)
        self.fixture.exam.violation_auto_lock_threshold = 3
        self.db.commit()
        self.start()
        def remind(kind, key):
            response = self.client.post(self.base+'/reminders', headers=self.headers,
                json={'kind': kind, 'external_id': str(key)})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()['data']
        key = uuid4()
        first = remind('object_phone', key)
        self.assertEqual(first['warning_count'], 1)
        self.assertEqual(first, remind('object_phone', key))
        for ms in range(0, 1500, 300):
            self.assertEqual(self.frame(ms).status_code, 200)
        result = self.client.get(self.base+'/warnings', headers=self.headers).json()
        self.assertEqual(result['meta']['warning_count'], 1)
        self.assertEqual([item['id'] for item in result['data']], [first['event_id']])
        self.assertEqual(remind('object_phone', uuid4())['warning_count'], 1)
        self.assertEqual(remind('HEAD_LEFT', uuid4())['warning_count'], 2)
        response = self.client.post(f'/api/v1/attempts/{self.fixture.progress.id}/violations',
            headers=self.headers, json={'type':'copy', 'severity':'high'})
        self.assertTrue(response.json()['data']['locked'])
        history = self.client.get('/api/v1/learning/alerts', headers=self.headers).json()['data']
        self.assertEqual(sum(row['occurrence_count'] for row in history), 3)
        self.assertTrue(all(row['attempt_number'] == self.fixture.progress.attempt_number for row in history))

    def remind(self, kind):
        response = self.client.post(self.base+'/reminders', headers=self.headers,
            json={'kind': kind, 'external_id': str(uuid4())})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data']

    def screened_frame(self, ms):
        self.stamp = self.start_stamp + timedelta(milliseconds=ms)
        response = self.client.post(self.base+'/frame', headers=self.headers, data={'screened': 'true'},
            files={'frame': ('camera.jpg', self.image, 'image/jpeg')})
        self.assertEqual(response.status_code, 200, response.text)

    def show_every_object(self):
        self.phone_box = (.25, .10, .39, .37)
        self.extra_objects = [
            Detection(class_id=i, class_name=label, confidence=.81, bbox=box)
            for i, label, box in [
                (1, 'book', (.64, .47, .90, .83)), (3, 'laptop', (.18, .64, .54, .96)),
                (4, 'headphone', (.15, .22, .19, .29)), (5, 'smartwatch', (.51, .44, .59, .53)),
                (0, 'person', (.76, .12, .99, .97))]]

    def test_browser_counts_every_object_at_once_and_server_only_confirms(self):
        from app.services.proctor_lock import warning_count
        self.install_worker(phone=True, face=True, eye_features=True)
        self.fixture.exam.violation_auto_lock_threshold = None
        self.db.commit()
        self.show_every_object()
        self.start()
        self.start_stamp = self.stamp
        kinds = ('object_phone', 'object_book', 'object_laptop', 'object_headphone',
                 'object_smartwatch', 'person_in_background')
        for count, kind in enumerate(kinds, 1):
            self.assertEqual(self.remind(kind)['warning_count'], count)
        for tick in range(300, 2700, 300):
            self.screened_frame(tick)
        rows = list(self.db.scalars(select(DetectionEvent)))
        self.assertEqual({(r.event_type, r.provider) for r in rows}, {(kind, 'local_yolo') for kind in kinds})
        self.assertTrue(all((r.evidence_json or {}).get('snapshots') for r in rows))
        # One lost frame starts a new server incident. It is still one offence.
        items, self.extra_objects = self.extra_objects, []
        for tick in range(2700, 4500, 300):
            self.screened_frame(tick)
        self.extra_objects = items
        for tick in range(4500, 7200, 300):
            self.screened_frame(tick)
        self.assertEqual(warning_count(self.db, self.fixture.progress.id), 6)

    def test_browser_alert_unseen_by_server_still_counts_and_locks(self):
        self.install_worker(phone=False, face=True, eye_features=True)
        self.fixture.exam.violation_auto_lock_threshold = 1
        self.db.commit()
        self.start()
        self.start_stamp = self.stamp
        for tick in range(0, 1500, 300):
            self.screened_frame(tick)
        self.assertTrue(self.remind('object_book')['locked'])
        row = self.db.scalar(select(DetectionEvent))
        self.assertEqual((row.provider, row.status), ('client_screening', 'NEW'))

    def test_server_counts_what_the_browser_missed_and_repeats_after_fallback(self):
        from app.services.proctor_lock import warning_count
        self.install_worker(phone=False, face=True, eye_features=True)
        self.fixture.exam.violation_auto_lock_threshold = None
        self.db.commit()
        self.show_every_object()
        self.start()
        self.start_stamp = self.stamp
        for tick in range(0, 1500, 300):
            self.screened_frame(tick)
        self.assertEqual(warning_count(self.db, self.fixture.progress.id), 5)
        self.assertEqual(self.remind('object_book')['warning_count'], 5)
        items, self.extra_objects = self.extra_objects, []
        for tick in range(1500, 3300, 300):
            self.frame(tick)
        self.extra_objects = [items[0]]
        for tick in range(3300, 5100, 300):
            self.frame(tick)
        self.assertEqual(warning_count(self.db, self.fixture.progress.id), 6)

    def test_browser_reports_a_real_second_offence_and_hidden_eyes_are_confirmed(self):
        from app.services.proctor_events import client_receipts, confirm_eyes_unclear
        self.install_worker(phone=True, face=True, eye_features=True)
        self.fixture.exam.violation_auto_lock_threshold = None
        self.db.commit()
        self.start()
        self.start_stamp = self.stamp
        self.remind('object_phone')
        for tick in range(300, 1500, 300):
            self.screened_frame(tick)
        for receipt in self.db.scalars(select(ProctorEventReceipt).where(
                ProctorEventReceipt.provider == 'client_screening')):
            receipt.created_at -= timedelta(seconds=10)
        self.db.commit()
        self.assertEqual(self.remind('object_phone')['warning_count'], 2)
        self.assertEqual(self.remind('EYES_UNCLEAR')['warning_count'], 3)
        row = confirm_eyes_unclear(self.db, self.fixture.progress.id, self.stamp)
        self.assertEqual((row.event_type, row.provider, row.occurrence_count), ('eyes_unclear', 'local_gaze', 1))
        self.assertIsNone(confirm_eyes_unclear(self.db, self.fixture.progress.id, self.stamp))

    def test_six_visible_alerts_count_once_each(self):
        from app.services.proctor_lock import warning_count
        self.install_worker(phone=True, face=True, eye_features=True)
        self.fixture.exam.violation_auto_lock_threshold = None
        self.db.commit()
        self.phone_box = (.25, .10, .39, .37)
        self.extra_objects = [
            Detection(class_id=i, class_name=label, confidence=.81, bbox=box)
            for i, label, box in [
                (1, 'book', (.64, .47, .90, .83)),
                (3, 'laptop', (.18, .64, .54, .96)),
                (4, 'headphone', (.15, .22, .19, .29)),
                (5, 'smartwatch', (.51, .44, .59, .53)),
                (0, 'person', (.76, .12, .99, .97)),
            ]]
        self.start()
        for tick in range(0, 2400, 300):
            self.assertEqual(self.frame(tick).status_code, 200)
        warnings = self.client.get(self.base+'/warnings', headers=self.headers).json()['data']
        self.assertEqual({r['event_type'] for r in warnings}, {
            'object_phone', 'object_book', 'object_laptop', 'object_headphone',
            'object_smartwatch', 'person_in_background'})
        self.assertEqual(len(warnings), 6)
        self.assertEqual(warning_count(self.db, self.db.scalar(select(DetectionEvent.attempt_id))), 6)

    def test_network_latency_two_people_phone_and_book_get_separate_reminders(self):
        self.install_worker(phone=True, face=True, eye_features=True)
        self.phone_confidence = .68
        self.extra_objects = [
            Detection(class_id=0, class_name='person', confidence=.77, bbox=(.76,.1,.99,1.)),
            Detection(class_id=1, class_name='book', confidence=.65, bbox=(.45,.55,.65,1.))]
        self.start()
        for tick in (0, 1100):
            self.assertEqual(self.frame(tick).status_code, 200)
        self.assertEqual(self.client.get(self.base+'/warnings', headers=self.headers).json()['data'], [])
        last_frame = self.frame(2200)
        self.assertEqual(last_frame.status_code, 200)
        self.assertTrue(last_frame.json()['data']['warnings_changed'])
        warnings = self.client.get(self.base+'/warnings', headers=self.headers).json()['data']
        self.assertEqual({r['event_type'] for r in warnings}, {'object_phone','object_book','person_in_background'})
        self.assertEqual(sum(bool(r.get('suspected')) for r in warnings), 2)

    def test_held_book_locks_at_once_but_background_phone_needs_confirmation(self):
        self.install_worker(phone=True, face=True, eye_features=True)
        self.fixture.exam.violation_auto_lock_threshold = 1
        self.db.commit()
        self.phone_box = (.81, .38, .999981, .76)
        self.extra_objects = [Detection(class_id=1, class_name='book', confidence=.8, bbox=(.3, .7, .58, .999727))]
        self.start()
        for tick in range(0, 1500, 300): self.frame(tick)
        teacher = self.fixture.headers(self.fixture.teacher)
        rows = {r.event_type: r for r in self.db.scalars(select(DetectionEvent))}
        self.assertEqual(set(rows), {'object_phone', 'object_book'})
        def review(kind, version, status):
            return self.client.patch(f'/api/v1/proctoring/events/{rows[kind].id}/review', headers=teacher,
                json={'status':status, 'expected_version':version}).json()['data']['attempt_lock']
        locked = review('object_phone', 0, 'REVIEWED')
        self.assertEqual((locked['warning_count'], locked['locked_by_policy'], locked['can_reopen']), (1, True, False))
        self.assertEqual(review('object_phone', 1, 'CONFIRMED')['warning_count'], 2)
        self.assertEqual(review('object_phone', 2, 'DISMISSED')['warning_count'], 1)
        released = review('object_book', 0, 'DISMISSED')
        self.assertEqual((released['warning_count'], released['can_reopen']), (0, True))

    def test_phone_beside_torso_after_background_clip_warns_and_counts_once(self):
        from app.services.proctor_lock import warning_count
        self.install_worker(phone=True, face=True, eye_features=True)
        self.person_box = (.24, .06, .80, 1.)
        self.phone_box = (.84, .56, 1., .97)
        self.start()
        def warnings():
            return self.client.get(self.base+'/warnings', headers=self.headers).json()['data']
        for tick in range(0, 1500, 300):
            self.frame(tick)
        self.assertEqual(warnings(), [])
        # Centre outside the person; the hand overlaps the right of the torso.
        self.phone_box = (.745, .61, .954, 1.)
        updates = [self.frame(tick).json()['data'].get('warnings_changed', False)
                   for tick in range(1500, 3900, 300)]
        self.assertEqual(updates.count(True), 1)
        self.assertTrue(updates[3])
        rows = warnings()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['event_type'], 'object_phone')
        self.assertTrue(rows[0]['suspected'])
        self.assertEqual(rows[0]['type_occurrence_count'], 1)
        self.assertEqual(warning_count(self.db, self.fixture.progress.id), 1)
        self.phone_box = (.84, .56, 1., .97)
        for tick in range(3900, 5400, 300):
            self.frame(tick)
        self.assertEqual(warnings(), rows)
        self.assertEqual(len(list(self.db.scalars(select(DetectionEvent)))), 2)

    def test_phone_overlapping_left_torso_beats_detached_object_and_rejects_glimpse(self):
        self.install_worker(phone=True, face=True, eye_features=True)
        self.person_box = (.28, .06, .78, 1.)
        self.phone_box = (.084, .499, .333, 1.)
        self.extra_objects = [Detection(class_id=2, class_name='cell phone',
            confidence=.94, bbox=(.81, .42, .96, .73))]
        self.start()
        for tick in (0, 300, 600):
            self.frame(tick)
        self.assertEqual(self.client.get(self.base+'/warnings', headers=self.headers).json()['data'], [])
        self.assertTrue(self.frame(900).json()['data']['warnings_changed'])
        row = self.db.scalar(select(DetectionEvent))
        self.assertEqual(row.metadata_json['object_context'], 'foreground')
        self.assertNotIn('review_reason', row.metadata_json)

    def test_face_background_and_competing_labels_do_not_warn_student(self):
        self.install_worker(face=True, eye_features=True)
        self.phone_box = (.24,.16,.34,.32)
        behind = (.77,.34,.94,.59)
        self.extra_objects = [Detection(class_id=1, class_name='book', confidence=.94, bbox=behind)]
        self.start()
        for ms in range(0, 1500, 300): self.frame(ms)
        reasons = {r.event_type: r.metadata_json['review_reason'] for r in self.db.scalars(select(DetectionEvent))}
        self.assertEqual(reasons, {'object_phone': 'ambiguous', 'object_book': 'background'})
        self.phone_box = (.3,.48,.48,.72)
        self.extra_objects = [Detection(class_id=i, class_name=label, confidence=score, bbox=self.phone_box)
            for i, label, score in [(1,'book',.90),(3,'laptop',.91)]]
        for ms in range(1500, 3300, 300): self.frame(ms)
        rows = list(self.db.scalars(select(DetectionEvent)))
        self.assertEqual(len(rows), 3)
        self.assertTrue(any(r.event_type == 'object_book' and r.metadata_json['review_reason'] == 'ambiguous' for r in rows))
        self.assertEqual(self.client.get(self.base+'/warnings', headers=self.headers).json()['data'], [])
        self.assertEqual(self.client.get('/api/v1/learning/alerts', headers=self.headers).json()['data'], [])

    def test_student_reports_then_teacher_corrects_and_can_reverse_feedback(self):
        from scripts.export_proctor_feedback import reviewed_examples
        self.install_worker(face=True, eye_features=True)
        self.start()
        for ms in range(0, 1500, 300): self.frame(ms)
        row = self.db.scalars(select(DetectionEvent)).one()
        request = {'kind': 'PROCTOR', 'attempt_id': str(row.attempt_id), 'event_id': str(row.id),
                   'reason': 'Chi co man hinh may tinh phia sau.'}
        url = '/api/v1/learning/reviews'
        result = self.client.post(url, headers=self.headers, json=request)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.client.post(url, headers=self.headers, json=request).json()['data']['id'], result.json()['data']['id'])
        self.assertTrue(self.client.get(self.base+'/warnings', headers=self.headers).json()['data'][0]['reported'])
        self.assertEqual(list(reviewed_examples(self.db)), [])
        teacher = self.fixture.headers(self.fixture.teacher)
        review_url = f'/api/v1/proctoring/events/{row.id}/review'
        correction = {'status': 'DISMISSED', 'expected_version': 0, 'correction': 'background_screen'}
        self.assertEqual(self.client.patch(review_url, headers=self.headers, json=correction).status_code, 403)
        corrected = self.client.patch(review_url, headers=teacher, json=correction)
        self.assertEqual(corrected.status_code, 200, corrected.text)
        self.assertEqual(corrected.json()['data']['attempt_lock']['warning_count'], 0)
        self.assertEqual(self.client.get(url, headers=self.headers).json()['data'][0]['status'], 'ACCEPTED')
        self.assertEqual(self.client.get(self.base+'/warnings', headers=self.headers).json()['data'], [])
        example, = reviewed_examples(self.db)
        self.assertEqual((example['prediction'], example['correction']), ('object_phone','background_screen'))
        self.assertTrue(example['samples'][0]['proposed_boxes'])
        self.assertEqual(self.client.patch(review_url, headers=teacher, json={'status':'CONFIRMED','expected_version':0}).status_code, 409)
        restored = self.client.patch(review_url, headers=teacher, json={'status':'CONFIRMED','expected_version':1})
        self.assertEqual(restored.json()['data']['attempt_lock']['warning_count'], 1)
        self.assertEqual(list(reviewed_examples(self.db)), [])

    def test_mixed_phone_boxes_use_the_visible_objects_own_confidence(self):
        self.install_worker(phone=True, face=True, eye_features=True)
        self.phone_box = (.81, .38, 1., .76)
        self.extra_objects = [Detection(class_id=2, class_name='cell phone', confidence=.58, bbox=(.3, .3, .5, .8))]
        self.start()
        for tick in range(0, 1500, 300): self.frame(tick)
        row = self.db.scalars(select(DetectionEvent)).one()
        self.assertNotIn('review_reason', row.metadata_json)
        self.assertEqual(row.severity.value, 'medium')
        self.assertAlmostEqual(float(row.confidence_score), .58)
        self.assertEqual(row.evidence_json['snapshots'][0]['bounding_boxes'], [[.3, .3, .5, .8]])

    def test_headphone_follows_the_phone_and_book_policy(self):
        self.install_worker(phone=False, face=True, eye_features=True)
        self.start()
        def headset(confidence):
            # Beside the head, inside the top third of the person where a phone is ambiguous.
            return Detection(class_id=4, class_name='headphone', confidence=confidence, bbox=(.25,.28,.29,.36))
        rows = select(DetectionEvent).where(DetectionEvent.event_type == 'object_headphone')
        self.extra_objects = [headset(.328)]
        for tick in range(0, 1600, 200): self.frame(tick)
        self.assertIsNone(self.db.scalar(rows))
        self.extra_objects = [headset(.60)]
        for tick in range(1600, 3200, 200): self.frame(tick)
        row, = self.db.scalars(rows).all()
        self.assertNotIn('review_reason', row.metadata_json)
        self.assertEqual((row.severity.value, row.message), ('medium', 'Camera nghi có tai nghe'))
        self.extra_objects = [headset(.90)]
        for tick in range(3200, 4800, 200): self.frame(tick)
        self.db.expire_all()
        row, = self.db.scalars(rows).all()  # A stronger view stays the same incident.
        self.assertEqual((row.severity.value, row.occurrence_count), ('high', 1))
        from app.services.proctor_lock import warning_count
        warnings = self.client.get(self.base+'/warnings', headers=self.headers).json()['data']
        self.assertEqual([(w['event_type'], w['suspected']) for w in warnings], [('object_headphone', True)])
        self.assertEqual(warning_count(self.db, row.attempt_id), 1)
        teacher = self.fixture.headers(self.fixture.teacher)
        response = self.client.patch(f'/api/v1/proctoring/events/{row.id}/review', headers=teacher,
            json={'status': 'DISMISSED', 'correction': 'no_object', 'expected_version': row.review_version})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(warning_count(self.db, row.attempt_id), 0)

    def test_headphone_over_the_eyes_waits_for_review_without_prompting_the_student(self):
        from app.proctoring.local_worker import object_candidates
        person = Detection(class_id=0, class_name='person', confidence=.9, bbox=(.1, .1, .9, 1.))
        def context(box):
            item = Detection(class_id=4, class_name='headphone', confidence=.9, bbox=box)
            (_, _, result), = object_candidates({'person': [person], 'headphone': [item], 'laptop': []},
                                                'headphone', (.3, .2, .7, .8))
            return result
        self.assertEqual(context((.34, .38, .38, .42)), 'ambiguous')
        self.assertEqual(context((.27, .42, .31, .50)), 'foreground')

    def test_edge_screen_needs_review_while_head_turns_reach_both_apis(self):
        self.install_worker(phone=True, face=True, eye_features=True)
        self.phone_box = (.813, .385, 1., .763)
        self.start()
        for ms in range(0, 3200, 200):
            self.blink = ms == 1400
            self.frame(ms)
        self.yaw = -32
        for ms in range(3200, 6800, 200): self.frame(ms)
        self.yaw = 32
        for ms in range(6800, 10400, 200): self.frame(ms)
        warnings = self.client.get(self.base+'/warnings', headers=self.headers).json()['data']
        self.assertEqual({w['direction_label'] for w in warnings}, {'Quay đầu sang trái', 'Quay đầu sang phải'})
        teacher = self.fixture.headers(self.fixture.teacher)
        url = f'/api/v1/proctoring/attempts/{self.fixture.progress.id}/timeline'
        timeline = self.client.get(url, headers=teacher).json()['data']
        self.assertTrue(timeline['gaze_calibrated'])
        self.assertEqual(timeline['attempt_lock']['warning_count'], 2)
        events = [item['event'] for item in timeline['entries'] if 'event' in item]
        self.assertEqual(len(events), 3)
        self.assertTrue(all(e['has_snapshot'] for e in events))
        phone = next(e for e in events if e['event_type'] == 'object_phone')
        self.assertEqual(phone['metadata']['review_reason'], 'clipped')
        self.assertEqual(phone['occurrence_count'], 1)
        # A fully visible phone must still warn, even inside the same cooldown.
        self.phone_box = (.3, .2, .5, .7)
        for ms in range(10400, 11800, 200): self.frame(ms)
        def phone_count():
            data = self.client.get(self.base+'/warnings', headers=self.headers).json()['data']
            return [w['type_occurrence_count'] for w in data if w['event_type'] == 'object_phone']
        self.assertEqual(phone_count(), [1])
        for version, status in enumerate(['REVIEWED', 'CONFIRMED', 'DISMISSED']):
            response = self.client.patch(f"/api/v1/proctoring/events/{phone['id']}/review", headers=teacher,
                json={'status': status, 'expected_version': version})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(phone_count(), [2, 2] if status == 'CONFIRMED' else [1])
            view = self.client.get(url+'?review_status='+status, headers=teacher).json()['data']
            self.assertEqual([item['event']['id'] for item in view['entries']], [phone['id']])
            self.assertEqual(view['summary'][status.lower()], 1)
            self.assertGreater(view['summary']['total'], 1)
            self.assertFalse(view['truncated'])
        self.assertEqual(self.client.get(url+'?review_status=INVALID', headers=teacher).status_code, 422)
        self.assertEqual(self.client.get(url+'?review_status=CONFIRMED', headers=teacher).json()['data']['entries'], [])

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
