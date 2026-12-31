"""Opt-in real loopback worker + isolated HTTP/DB/WS test. Prerecorded input, NOT webcam proof."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import os
from pathlib import Path
from time import monotonic, sleep
from unittest import TestCase, skipUnless
from unittest.mock import patch

from PIL import Image
from sqlalchemy import select

from app.core.config import settings
from app.core.security import create_access_token
from app.models.entities import DetectionEvent
from proctor_worker.protocol import BACKEND, MODELS
from proctor_worker.yolo_model import VALIDATION_IMAGE
from tests import test_live_proctor_pipeline as fixtures


@skipUnless(os.environ.get('PROCTOR_WORKER_HTTP_TESTS') == '1', 'Requires the provisioned loopback worker; prerecorded input only')
class RealWorkerHTTPTests(TestCase):
    def test_face_preview_and_four_sustained_head_directions(self):
        # Fixed archived camera examples played at 5 Hz on the fixture clock.
        # Repetition exercises the pipeline, not real-world model accuracy.
        pipeline = fixtures.LiveProctorPipelineTests()
        pipeline.setUp()
        self.addCleanup(pipeline.doCleanups)
        self.enterContext(patch.object(settings, 'PROCTOR_MODELS', {'local_gaze': settings.PROCTOR_MODELS['local_gaze']}))
        pipeline.start()
        self.addCleanup(lambda: pipeline.client.delete(pipeline.base + '/input', headers=pipeline.headers))
        folder = BACKEND.parent / 'lich su train/lich su train lan3/screenshots_gaze'

        def play(name, count):
            with Image.open(folder / name) as image:
                image.thumbnail((640, 640))
                output = BytesIO()
                image.convert('RGB').save(output, format='JPEG', quality=75)
            for _ in range(count):
                pipeline.stamp += timedelta(milliseconds=200)
                res = pipeline.client.post(pipeline.base + '/frame', headers=pipeline.headers,
                    data={'preview': 'true'}, files={'frame': ('camera.jpg', output.getvalue(), 'image/jpeg')})
                self.assertEqual(res.status_code, 200, res.text)
                data = res.json()['data']
                self.assertTrue(data['processed'])
            return data

        neutral = 'manual_20261103_111224.jpg'
        cases = [
            ('QUAY_SANG_TRAI', '102657', 'HEAD_LEFT'),
            ('QUAY_SANG_PHAI', '102611', 'HEAD_RIGHT'),
            ('NGUA_LEN_TREN', '102605', 'HEAD_UP'),
            ('CUI_XUONG_BAN', '111314', 'HEAD_DOWN'),
        ]
        self.assertEqual(play(neutral, 16)['gaze_calibration']['status'], 'READY')
        cropped = play('alert_CUI_XUONG_BAN_20261103_102458.jpg', 1)['preview']
        self.assertEqual(cropped['face']['status'], 'out_of_frame')
        self.assertEqual(cropped['head'], 'HEAD_INVALID')
        self.assertFalse(pipeline.db.scalars(select(DetectionEvent)).all())
        with pipeline.client.websocket_connect('/api/v1/proctoring/ws') as socket:
            socket.send_json({'type': 'auth', 'token': create_access_token(str(pipeline.fixture.teacher.id), 'teacher')})
            self.assertEqual(socket.receive_json()['type'], 'ready')
            for label, suffix, direction in cases:
                self.assertEqual(play(neutral, 5)['preview']['head'], 'HEAD_NEUTRAL')
                overlay = play(f'alert_{label}_20261103_{suffix}.jpg', 16)['preview']
                self.assertEqual(overlay['head'], direction)
                self.assertEqual(overlay['face']['status'], 'detected')
                self.assertEqual(len(overlay['face']['bbox']), 4)
            socket.send_text('ping')
            created = set()
            while (message := socket.receive_json())['type'] != 'ping':
                if message['type'] == 'proctor_event_created':
                    created.add(message['data']['id'])
        rows = pipeline.db.scalars(select(DetectionEvent).where(DetectionEvent.event_type == 'head_turned')).all()
        self.assertEqual({r.metadata_json['label'] for r in rows}, {label for label, _, _ in cases})
        self.assertTrue(all(str(r.id) in created and r.severity.value == 'high' for r in rows))
        warnings = pipeline.client.get(pipeline.base + '/warnings', headers=pipeline.headers).json()['data']
        self.assertTrue({str(r.id) for r in rows} <= {w['id'] for w in warnings})

    def test_smartwatch_montage_persists_watch_and_face_absence(self):
        # Visual review found that Train 3's phone boxes enclosed smartwatches.
        self.verify_delivery(MODELS / 'yolo26_results/yolo26n_eval_conf025/val_batch0_labels.jpg',
                             {'object_smartwatch', 'face_not_detected'})

    @skipUnless(os.environ.get('PROCTOR_PHONE_SAMPLES'), 'Explicit public phone photo fixtures required')
    def test_real_closeup_phone_reaches_database_teacher_and_student(self):
        self.verify_delivery(Path(os.environ['PROCTOR_PHONE_SAMPLES'])/'closeup.jpg',
                             {'object_phone', 'face_not_detected'})

    @skipUnless(os.environ.get('PROCTOR_PHONE_SAMPLES'), 'Explicit public phone photo fixtures required')
    def test_real_phone_over_laptop_reaches_database_teacher_and_student(self):
        self.verify_delivery(Path(os.environ['PROCTOR_PHONE_SAMPLES'])/'desk.jpg',
                             {'object_phone', 'face_not_detected'})

    def test_train4_headphone_reaches_database_teacher_and_student(self):
        # First tile is the annotated earbud close-up from the supplied Train 4 montage.
        self.verify_delivery(VALIDATION_IMAGE, {'object_headphone', 'face_not_detected'}, first_tile=True)

    def verify_delivery(self, source, required, first_tile=False):
        pipeline = fixtures.LiveProctorPipelineTests()
        pipeline.setUp()
        self.addCleanup(pipeline.doCleanups)
        pipeline.start()
        self.addCleanup(lambda: pipeline.client.delete(pipeline.base + '/input', headers=pipeline.headers))
        with Image.open(source) as image:
            if first_tile:
                image = image.crop((0, 0, image.width // 4, image.height // 4))
            image.thumbnail((640, 640))
            output = BytesIO()
            image.convert('RGB').save(output, format='JPEG', quality=75)
        pipeline.image = output.getvalue()
        pipeline.start_time = datetime.now(timezone.utc)
        deadline = monotonic() + 30
        stamps, kinds = [], set()
        with pipeline.client.websocket_connect('/api/v1/proctoring/ws') as socket:
            socket.send_json({'type': 'auth', 'token': create_access_token(str(pipeline.fixture.teacher.id), 'teacher')})
            self.assertEqual(socket.receive_json()['type'], 'ready')
            while monotonic() < deadline:
                started = monotonic()
                tick = int((datetime.now(timezone.utc) - pipeline.start_time).total_seconds() * 1000)
                stamps.append(tick)
                response = pipeline.frame(tick)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.json()['data']['processed'])
                kinds = set(pipeline.db.scalars(select(DetectionEvent.event_type)))
                if required <= kinds:
                    break
                sleep(max(0, .1 - (monotonic() - started)))
            self.assertTrue(required <= kinds, f'Observed events: {sorted(kinds)}; frame gaps ms: {[b-a for a,b in zip(stamps,stamps[1:])]}')
            socket.send_text('ping')
            created = []
            while True:
                message = socket.receive_json()
                if message['type'] == 'ping':
                    break
                if message['type'] == 'proctor_event_created':
                    created.append(message['data']['id'])
        rows = pipeline.db.scalars(select(DetectionEvent).where(DetectionEvent.event_type.in_(required))).all()
        self.assertTrue(all(str(row.id) in created and not row.is_simulated for row in rows))
        warnings = pipeline.client.get(pipeline.base + '/warnings', headers=pipeline.headers).json()['data']
        for row in rows:
            if (row.metadata_json or {}).get('review_reason'):
                self.assertNotIn(str(row.id), [item['id'] for item in warnings])
                result = pipeline.client.patch(f'/api/v1/proctoring/events/{row.id}/review',
                    headers=pipeline.fixture.headers(pipeline.fixture.teacher),
                    json={'status':'CONFIRMED', 'expected_version':row.review_version})
                self.assertEqual(result.status_code, 200, result.text)
        warnings = pipeline.client.get(pipeline.base + '/warnings', headers=pipeline.headers).json()['data']
        self.assertTrue(required <= {item['event_type'] for item in warnings})
        self.assertTrue(all(item['id'] in created for item in warnings))
        print(f'PRERECORDED real worker: {len(stamps)} frames; {sorted(required)} delivered to teacher and student; physical webcam NOT tested')
