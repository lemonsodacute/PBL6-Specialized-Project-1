"""An uploaded exam recording is evidence: later uploads are added, never replace it."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from app.api import media
from app.api.v1 import proctoring
from app.models.entities import ProctorEventReceipt, ProctoringSession
from tests import test_teacher_results as fixtures


class AttemptRecordingTests(TestCase):
    def setUp(self):
        self.f = fixtures.TeacherResultsTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        ProctorEventReceipt.__table__.create(self.f.db.get_bind())
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(proctoring, 'RECORDING_DIR', self.root))
        self.enterContext(patch.object(media, 'RECORDING_DIR', self.root))
        self.attempt = self.f.progress
        self.f.db.add(ProctoringSession(id=uuid4(), attempt_id=self.attempt.id))
        self.f.db.commit()

    def upload(self, content, actor=None):
        return self.f.client.post(f'/api/v1/proctoring/sessions/{self.attempt.id}/recording',
            headers=self.f.headers(actor or self.f.active), files={'recording': ('r.webm', content, 'video/webm')})

    def get(self, url, actor):
        return self.f.client.get(url, headers=self.f.headers(actor))

    def test_every_upload_is_kept_and_listed_for_the_teacher(self):
        urls = [self.upload(content).json()['data']['recording_url'] for content in (b'original', b'second', b'third')]
        self.assertEqual(len(set(urls)), 3)
        timeline = self.get(f'/api/v1/proctoring/attempts/{self.attempt.id}/timeline', self.f.teacher)
        self.assertEqual(timeline.status_code, 200, timeline.text)
        data = timeline.json()['data']
        self.assertEqual([part['url'] for part in data['recordings']], urls)
        self.assertEqual(data['recording_url'], urls[0])
        for url, content in zip(urls, (b'original', b'second', b'third')):
            self.assertEqual(self.get(url, self.f.teacher).content, content)
            self.assertEqual(self.get(url, self.f.other).status_code, 403)

    def test_refused_uploads_leave_nothing_behind_and_keep_earlier_parts(self):
        self.upload(b'original')
        self.assertEqual(self.upload(b'').status_code, 422)
        self.assertEqual(self.upload(b'x', self.f.teacher).status_code, 403)
        with patch.object(proctoring, 'MAX_ATTEMPT_RECORDING_BYTES', 10):
            self.assertEqual(self.upload(b'too large').status_code, 413)
        with patch.object(proctoring, 'MAX_RECORDING_PARTS', 1):
            self.assertEqual(self.upload(b'one more').status_code, 409)
        self.assertEqual([path.read_bytes() for path in self.root.iterdir()], [b'original'])

    def test_media_route_rejects_unknown_parts(self):
        self.upload(b'original')
        for name in (f'{self.attempt.id}-2.webm', f'{self.attempt.id}-x.webm', f'{self.attempt.id}-200.webm'):
            self.assertEqual(self.get(f'/uploads/recordings/{name}', self.f.teacher).status_code, 404)
