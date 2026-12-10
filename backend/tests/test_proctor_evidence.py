from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID
import os
from PIL import Image
from app.core.config import settings
from app.models.entities import DetectionEvent
from app.proctoring.adapters import MonitoringFrame
from app.proctoring.evidence_buffer import EvidenceFrame, GazeEvidenceBuffer
from app.services import proctor_evidence
from tests import test_proctor_alerts


def picture(color='red'):
    stream = BytesIO(); Image.new('RGB', (80, 60), color).save(stream, format='PNG')
    return stream.getvalue()


class ProctorEvidenceTests(TestCase):
    def setUp(self):
        self.h = test_proctor_alerts.ProctorAlertsTests(); self.h.setUp(); self.addCleanup(self.h.doCleanups)
        self.db, self.f = self.h.db, self.h.fixture

    def saved_event(self):
        event = self.h.ingest().json()['data']['event']
        row = self.db.get(DetectionEvent, UUID(event['id']))
        files = []
        proctor_evidence.attach(row, [EvidenceFrame(picture(), datetime.now(timezone.utc), (), ((.1, .2, .7, .9),))], files)
        self.db.commit()
        return row, files

    def test_private_photograph_pixels_boxes_permissions_and_sample_binding(self):
        row, files = self.saved_event()
        detail = self.h.call('GET', f'/events/{row.id}').json()['data']
        self.assertTrue(detail['has_snapshot'])
        sample = detail['evidence']['snapshots'][0]
        self.assertEqual(sample['bounding_boxes'], [[.1, .2, .7, .9]])
        self.assertNotIn(str(settings.PROCTOR_EVIDENCE_ROOT), str(detail))
        path = f'/events/{row.id}/evidence?sample_id={sample["id"]}'
        response = self.h.call('GET', path)
        self.assertEqual(response.status_code, 200, response.text[:100] if response.status_code != 200 else '')
        self.assertIn('no-store', response.headers['cache-control'])
        with Image.open(BytesIO(response.content)) as image:
            self.assertEqual(image.size, (80, 60)); self.assertGreater(image.getpixel((10, 10))[0], 240)
        for actor in (self.f.active, self.f.other):
            self.assertEqual(self.h.call('GET', path, actor=actor).status_code, 403)
        self.assertEqual(self.h.call('GET', path, actor=self.f.admin).status_code, 200)
        self.assertEqual(self.h.call('GET', f'/events/{row.id}/evidence?sample_id={"b"*32}').status_code, 404)
        self.assertEqual(self.h.call('GET', f'/events/{row.id}/evidence?sample_id=../secret').status_code, 422)
        self.assertEqual(self.h.client.get('/uploads/'+files[0].name).status_code, 401)

    def test_expired_missing_and_failed_image_do_not_invent_evidence(self):
        row, files = self.saved_event()
        files[0].unlink()
        self.assertEqual(self.h.call('GET', f'/events/{row.id}/evidence').status_code, 404)
        evidence = dict(row.evidence_json)
        evidence['snapshots'] = [{**evidence['snapshots'][0], 'expires_at': (datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()}]
        row.evidence_json = evidence; self.db.commit()
        self.assertFalse(self.h.call('GET', f'/events/{row.id}').json()['data']['has_snapshot'])
        row.evidence_json = None
        proctor_evidence.attach(row, [EvidenceFrame(b'not-an-image', datetime.now(timezone.utc))], [])
        self.db.commit()
        self.assertFalse(self.h.call('GET', f'/events/{row.id}').json()['data']['has_snapshot'])

    def test_bounded_immutable_samples_cleanup_and_transaction_discard(self):
        row, files = self.saved_event(); first = row.evidence_json['snapshots'][0]
        stamp = datetime.now(timezone.utc)
        frames = [EvidenceFrame(picture('blue'), stamp+timedelta(seconds=i)) for i in range(10)]
        proctor_evidence.attach(row, frames, files)
        self.assertEqual(len(row.evidence_json['snapshots']), 6)
        self.assertEqual(row.evidence_json['snapshots'][0], first)
        proctor_evidence.attach(row, frames, files)
        self.assertEqual(len(files), 6)
        unrelated = settings.PROCTOR_EVIDENCE_ROOT/'keep.txt'; unrelated.write_text('keep')
        old = (datetime.now(timezone.utc)-timedelta(days=31)).timestamp()
        os.utime(files[0], (old, old)); proctor_evidence.cleanup_expired()
        self.assertFalse(files[0].exists()); self.assertTrue(files[1].exists()); self.assertTrue(unrelated.exists())
        proctor_evidence.discard(files)
        self.assertFalse(any(path.exists() for path in files)); self.assertTrue(unrelated.exists())

    def test_gaze_buffer_never_selects_neutral_invalid_future_or_unbounded_frames(self):
        buffer = GazeEvidenceBuffer(); stamp = datetime.now(timezone.utc)
        def observe(seconds, labels, valid=True, content=None):
            buffer.observe(MonitoringFrame(content or picture('red' if labels else 'blue'), 'image/png', stamp+timedelta(seconds=seconds)), labels, valid=valid)
        observe(0, ('LIEC_SANG_TRAI',)); observe(.2, ()); observe(.4, ('LIEC_SANG_PHAI',), valid=False)
        samples = buffer.select(stamp+timedelta(seconds=1))
        self.assertEqual(len(samples), 1); self.assertEqual(samples[0].directions, ('LIEC_SANG_TRAI',))
        self.assertEqual(buffer.select(stamp+timedelta(seconds=1), intervals=[]), [])
        self.assertEqual(buffer.select(stamp+timedelta(seconds=1), intervals=[(stamp.timestamp(), stamp.timestamp()+.2, {'QUAY_SANG_PHAI'})]), [])
        self.assertEqual(buffer.select(stamp-timedelta(seconds=1)), [])
        for i in range(1, 50): observe(i, ('LIEC_SANG_TRAI',), content=b'x'*700000)
        self.assertLessEqual(sum(len(item.content) for item in buffer.samples), 2*1024*1024)
        self.assertLessEqual(len(buffer.select(stamp+timedelta(seconds=49))), 6)
        self.assertEqual(buffer.select(stamp+timedelta(seconds=90)), [])
