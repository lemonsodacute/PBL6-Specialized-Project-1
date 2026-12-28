"""A browser that always reports "normal" is still checked, and silence is visible."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
from unittest import TestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from PIL import Image

from app.api.v1 import proctor_alerts
from app.core.config import settings
from app.models.entities import ProctorEventReceipt, ProctoringSession, ProctorModelHealth
from app.proctoring import spot_check
from app.proctoring.local_policy import local_models
from tests import test_teacher_results as fixtures


class SpotCheckTests(TestCase):
    def setUp(self):
        self.clock = 10_000.0
        self.enterContext(patch.object(spot_check.time, 'monotonic', lambda: self.clock))
        self.enterContext(patch.object(spot_check, '_attempts', {}))
        self.enterContext(patch.object(spot_check, '_started', self.clock))
        self.id = uuid4()

    def test_a_burst_is_requested_within_the_interval_until_all_frames_arrive(self):
        self.assertEqual(spot_check.frames_wanted(self.id), 0)
        self.clock += spot_check.INTERVAL_SECONDS[0] - 1
        self.assertEqual(spot_check.frames_wanted(self.id), 0)
        self.clock += spot_check.INTERVAL_SECONDS[1]
        self.assertEqual(spot_check.frames_wanted(self.id), spot_check.FRAMES)
        spot_check.frame_received(self.id)  # Received but dropped by a busy worker.
        self.assertEqual(spot_check.frames_wanted(self.id), spot_check.FRAMES)
        for _ in range(spot_check.FRAMES):
            spot_check.frame_analysed(self.id)
        self.assertEqual(spot_check.frames_wanted(self.id), 0)

    def test_ordinary_frames_do_not_postpone_the_next_check(self):
        spot_check.frames_wanted(self.id)
        for _ in range(spot_check.INTERVAL_SECONDS[1] + 1):
            self.clock += 1
            spot_check.frame_analysed(self.id)
        self.assertEqual(spot_check.frames_wanted(self.id), spot_check.FRAMES)

    def test_an_overloaded_worker_is_not_asked_forever(self):
        spot_check.frames_wanted(self.id)
        self.clock += spot_check.INTERVAL_SECONDS[1]
        self.assertEqual(spot_check.frames_wanted(self.id), spot_check.FRAMES)
        self.clock += spot_check.REQUEST_SECONDS + 1
        self.assertEqual(spot_check.frames_wanted(self.id), 0)

    def test_an_honest_browser_is_never_reported_missing(self):
        # Worst case: longest interval, polling every 20 s, one frame per second.
        with patch.object(spot_check._random, 'uniform', lambda low, high: high):
            started = datetime.now(timezone.utc)
            for _ in range(60):
                self.clock += 20
                for _ in range(spot_check.frames_wanted(self.id)):
                    self.clock += 1
                    spot_check.frame_received(self.id)
                    spot_check.frame_analysed(self.id)
                self.assertEqual(spot_check.input_status(self.id, started), 'ok')

    def test_silence_is_reported_without_any_request_from_the_browser(self):
        now = datetime.now(timezone.utc)
        self.assertEqual(spot_check.input_status(self.id, now - timedelta(hours=1)), 'ok')  # Server just restarted.
        self.clock += spot_check.SILENCE_SECONDS + 1
        self.assertEqual(spot_check.input_status(self.id, now), 'ok')  # Attempt just started.
        self.assertEqual(spot_check.input_status(self.id, now - timedelta(hours=1)), 'missing')
        spot_check.frame_received(self.id)
        self.assertEqual(spot_check.input_status(self.id, now - timedelta(hours=1)), 'ok')

    def test_old_attempts_are_forgotten(self):
        spot_check.frame_received(self.id)
        self.clock += spot_check.FORGET_SECONDS + 1
        spot_check.frame_received(uuid4())
        self.assertNotIn(self.id, spot_check._attempts)


class SpotCheckApiTests(TestCase):
    def setUp(self):
        self.f = fixtures.TeacherResultsTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        for model in (ProctorEventReceipt, ProctorModelHealth):
            model.__table__.create(self.f.db.get_bind())
        self.attempt = self.f.progress
        self.f.exam.require_camera = True
        self.f.db.add(ProctoringSession(id=uuid4(), attempt_id=self.attempt.id, camera_enabled=True))
        self.f.db.commit()
        self.enterContext(patch.object(spot_check, '_attempts', {}))
        self.enterContext(patch.multiple(settings, PROCTOR_MODEL_ENABLED=True, PROCTOR_MODELS=local_models(), PROCTOR_CLIENT_SCREENING=True))

    def get(self, path, actor):
        response = self.f.client.get('/api/v1' + path, headers=self.f.headers(actor))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data']

    def test_browser_is_asked_and_its_frames_are_counted(self):
        path = f'/proctoring/sessions/{self.attempt.id}'
        self.assertNotIn('spot_check_frames', self.get(path + '/input-capabilities', self.f.active))
        spot_check._attempts[self.attempt.id].due = 0
        self.assertEqual(self.get(path + '/input-capabilities', self.f.active)['spot_check_frames'], spot_check.FRAMES)
        image = BytesIO()
        Image.new('RGB', (32, 24)).save(image, 'JPEG')
        for state, remaining in (('DEGRADED', spot_check.FRAMES), ('ACTIVE', spot_check.FRAMES - 1)):
            with patch.object(proctor_alerts.runtime, 'process_frame', AsyncMock(return_value=([], [('local_yolo', state, None)]))):
                sent = self.f.client.post(f'/api/v1{path}/frame', headers=self.f.headers(self.f.active),
                    files={'frame': ('camera.jpg', image.getvalue(), 'image/jpeg')})
            self.assertEqual(sent.status_code, 200, sent.text)
            self.assertEqual(self.get(path + '/input-capabilities', self.f.active)['spot_check_frames'], remaining)

    def test_teacher_sees_missing_images_in_the_roster_and_the_attempt(self):
        def status():
            rows = self.get(f'/attempts?exam_id={self.f.exam.id}&compact=true', self.f.teacher)
            row = next(row for row in rows if row['id'] == str(self.attempt.id))
            finished = next(row for row in rows if row['id'] == str(self.f.submitted.id))
            self.assertIsNone(finished['camera_input'])
            return row['camera_input'], self.get(f'/proctoring/attempts/{self.attempt.id}/timeline', self.f.teacher)['camera_input']
        self.assertEqual(status(), ('ok', 'ok'))
        with patch.object(spot_check, 'SILENCE_SECONDS', -1):
            self.assertEqual(status(), ('missing', 'missing'))
        with patch.object(settings, 'PROCTOR_MODEL_ENABLED', False):
            self.assertEqual(status(), (None, None))
