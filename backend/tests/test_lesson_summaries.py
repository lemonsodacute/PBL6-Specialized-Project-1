from datetime import timedelta
from unittest import TestSuite
from unittest.mock import patch
from uuid import UUID, uuid4
import base64
import subprocess
import time
from sqlalchemy import delete
from sqlalchemy.orm import Session
from tests.test_class_recordings import RecordingTests
from app.models.entities import ClassEnrollment, RecordingSummary
from app.services import lesson_summaries as service
from app.services.ai_provider import AIProviderError

TRANSCRIPT = '[0s] HTTP là giao thức trao đổi dữ liệu giữa máy khách và máy chủ. [30s] Mã 404 cho biết không tìm thấy tài nguyên.'
CONTENT = {'overview':'Buổi học giới thiệu HTTP và ý nghĩa mã phản hồi.', 'chapters':[
    {'seconds':0,'title':'Giao thức HTTP','summary':'HTTP dùng để trao đổi dữ liệu.', 'source_excerpt':'HTTP là giao thức trao đổi dữ liệu'}],
    'questions':[{'question':'Mã 404 có ý nghĩa gì?', 'answer':'Không tìm thấy tài nguyên.', 'source_excerpt':'Mã 404 cho biết không tìm thấy tài nguyên.'}]}


class LessonTests(RecordingTests):
    def setUp(self):
        super().setUp()
        RecordingSummary.__table__.create(self.engine)
        self.begin(); self.media = self.complete()
        self.rec_post(self.media, 'publish')
        self.path = f'/api/v1/recordings/{self.media.id}/summary'

    def draft(self):
        row = RecordingSummary(recording_id=self.media.id, status='DRAFT', version=1,
            transcript=TRANSCRIPT, source='transcript', content=CONTENT)
        self.db.add(row); self.db.commit(); return row

    def get_summary(self, actor=None):
        return self.client.get(self.path, headers=self.headers(actor))

    def publication(self, publish=True, version=1, actor=None):
        return self.client.post(self.path+'/publication', json={'publish':publish,'expected_version':version}, headers=self.headers(actor))

    def test_lesson_draft_hidden_publish_revocation_and_owner(self):
        self.draft()
        self.assertIsNone(self.get_summary(self.student).json()['data']['summary'])
        self.assertIn(self.get_summary(self.other).status_code, (403,404))
        self.assertEqual(self.publication(actor=self.student).status_code, 403)
        published = self.publication(); self.assertEqual(published.status_code, 200, published.text)
        view = self.get_summary(self.student).json()['data']['summary']
        self.assertEqual(view['content'], CONTENT); self.assertNotIn('transcript', view)
        self.db.execute(delete(ClassEnrollment).where(ClassEnrollment.student_id == self.student.id)); self.db.commit()
        self.assertIn(self.get_summary(self.student).status_code, (403,404))

    def test_lesson_edit_invalid_citation_time_and_version(self):
        row = self.draft()
        def edit(content, version=1):
            return self.client.put(self.path, json={'expected_version':version,'content':content}, headers=self.headers())
        self.assertEqual(edit(CONTENT, 2).status_code, 409)
        invalid = {**CONTENT, 'chapters':[{**CONTENT['chapters'][0], 'seconds':91}]}
        self.assertEqual(edit(invalid).status_code, 422)
        invalid = {**CONTENT, 'questions':[{**CONTENT['questions'][0], 'source_excerpt':'Invented source material'}]}
        self.assertEqual(edit(invalid).status_code, 422)
        self.publication()
        saved = edit({**CONTENT,'overview':'Bản tóm tắt đã được giảng viên chỉnh sửa.'},2)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()['data']['status'], 'DRAFT')
        self.assertIsNone(self.get_summary(self.student).json()['data']['summary'])

    def test_lesson_generate_job_creates_draft_only_and_retries_failure(self):
        self.enterContext(patch('app.services.lesson_summaries.SessionLocal', side_effect=lambda: Session(self.engine)))
        self.enterContext(patch('app.services.lesson_summaries.OpenAICompatibleClient.validate_config', return_value='https://example.test'))
        with patch('app.services.lesson_summaries.OpenAICompatibleClient.complete', return_value=CONTENT) as provider:
            response = self.client.post(self.path+'/generate', json={'source':'transcript','transcript':TRANSCRIPT,'expected_version':0}, headers=self.headers())
        self.assertEqual(response.status_code, 202, response.text); self.assertEqual(provider.call_count, 1)
        self.db.expire_all()
        row = self.db.get(RecordingSummary, self.media.id)
        self.assertEqual(row.status, 'DRAFT'); self.assertEqual(row.content, CONTENT)
        self.assertIsNone(self.get_summary(self.student).json()['data']['summary'])
        with patch('app.services.lesson_summaries.OpenAICompatibleClient.complete', side_effect=AIProviderError('AI_RATE_LIMITED')):
            response = self.client.post(self.path+'/generate', json={'source':'transcript','transcript':TRANSCRIPT,'expected_version':row.version}, headers=self.headers())
        self.assertEqual(response.status_code, 202, response.text)
        self.db.expire_all(); row = self.db.get(RecordingSummary, self.media.id)
        self.assertEqual(row.status, 'FAILED'); self.assertIsNone(row.content)
        self.assertTrue(row.error_message)

    def test_lesson_worker_recording_path_and_no_auto_publish(self):
        job = uuid4()
        row = RecordingSummary(recording_id=self.media.id,status='PROCESSING',version=1,source='recording',job_id=job)
        self.db.add(row); self.db.commit()
        with patch('app.services.lesson_summaries.SessionLocal', side_effect=lambda: Session(self.engine)), \
             patch('app.services.lesson_summaries.OpenAICompatibleClient.validate_config'), \
             patch('app.services.lesson_summaries.transcribe_recording', return_value=TRANSCRIPT) as audio, \
             patch('app.services.lesson_summaries.OpenAICompatibleClient.complete', return_value=CONTENT):
            service.run_job(self.media.id, job, self.teacher.id)
        self.db.expire_all(); row = self.db.get(RecordingSummary, self.media.id)
        self.assertEqual(audio.call_count, 1); self.assertEqual(row.status, 'DRAFT')
        self.assertEqual(row.transcript, TRANSCRIPT); self.assertIsNone(row.published_at)

    def test_lesson_missing_audio_dependency_and_processing_conflict(self):
        with patch('app.services.lesson_summaries.ffmpeg_executable', return_value=None):
            response = self.client.post(self.path+'/generate', json={'source':'recording'}, headers=self.headers())
        self.assertEqual(response.status_code, 503)
        row = self.draft(); row.status = 'PROCESSING'; self.db.commit()
        response = self.client.post(self.path+'/generate', json={'source':'transcript','transcript':TRANSCRIPT,'expected_version':1}, headers=self.headers())
        self.assertEqual(response.status_code, 409)

    def test_lesson_real_audio_extraction_with_fixture_provider(self):
        # Synthetic tone/video exercises FFmpeg without sending classroom data to AI.
        executable = service.ffmpeg_executable()
        self.assertIsNotNone(executable, 'Install backend requirements for the audio pipeline test.')
        media_path = self.storage.path(self.media.storage_key)
        subprocess.run([executable, '-nostdin', '-y', '-loglevel', 'error', '-f', 'lavfi', '-i',
            'color=c=teal:s=160x90:d=1', '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=16000',
            '-t', '1', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(media_path)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.media.file_size_bytes, self.media.duration_seconds = media_path.stat().st_size, 1
        self.db.commit()
        from unittest.mock import Mock
        from app.core.config import get_settings
        client = Mock()
        client.complete.return_value = {'segments':[{'seconds':0,'text':'Explicit fixture transcript.'}]}
        with patch('app.services.lesson_summaries.get_recording_storage', return_value=self.storage):
            transcript = service.transcribe_recording(self.media, client, time.monotonic()+60, get_settings())
        self.assertEqual(transcript, '[0s] Explicit fixture transcript.')
        audio = client.complete.call_args.kwargs['messages'][1]['content'][1]['input_audio']
        self.assertEqual(audio['format'], 'mp3')
        self.assertGreater(len(base64.b64decode(audio['data'])), 100)


def load_tests(loader, tests, pattern):
    return TestSuite(LessonTests(name) for name in loader.getTestCaseNames(LessonTests) if name.startswith('test_lesson_'))
