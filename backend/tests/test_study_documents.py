"""Regression tests use private temporary storage, SQLite and a simulated provider."""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from docx import Document
from pypdf import PdfReader, PdfWriter
from sqlalchemy import select

from app.models.entities import AIActivity, AttemptStatus, SupportTurn
from app.services import lesson_summaries as lessons
from app.services import question_document_drafts as storage
from app.services import study_documents as study
from app.services.question_document_extract import MIME_TYPES, DocumentError
from tests import test_question_documents as documents
from tests import test_support_assistant as support

LINE1 = 'Venus has a dense atmosphere of carbon dioxide and clouds of sulfuric acid.'
LINE2 = 'Neptune has powerful winds and the longest orbital period among the planets.'


def two_pages():
    writer = PdfWriter()
    for line in (LINE1, LINE2):
        writer.add_page(PdfReader(BytesIO(documents.pdf_bytes(line))).pages[0])
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


class StudyTests(TestCase):
    headers = support.SupportAssistantTests.headers
    attempt = support.SupportAssistantTests.attempt
    start = support.SupportAssistantTests.start
    data = support.SupportAssistantTests.data
    act = support.SupportAssistantTests.act

    def setUp(self):
        support.SupportAssistantTests.setUp(self)
        self.enterContext(patch.object(storage, 'DOCUMENT_ROOT', Path(self.enterContext(TemporaryDirectory()))))
        self.enterContext(patch.object(study, 'provider_configured', return_value=False))
        self.session = self.start()
        self.base = f"/api/v1/support-assistant/sessions/{self.session['id']}/documents"

    def upload(self, content=None, ext='pdf'):
        result = self.client.post(self.base, headers=self.headers(self.student),
            files={'document': ('lecture.' + ext, content or two_pages(), MIME_TYPES[ext])})
        doc = self.data(result)
        self.path = self.base + '/' + doc['id']
        return doc

    def ask(self, question, actor=None, **scope):
        return self.client.post(self.path + '/ask', headers=self.headers(actor or self.student),
                                json={'question': question, **scope})

    def test_pdf_exact_quote_page_range_and_no_history(self):
        doc = self.upload()
        self.assertEqual(doc['page_count'], 2)
        response = self.ask('Neptune')
        self.assertIn('no-store', response.headers.get('cache-control', ''))
        answer = self.data(response)
        self.assertEqual(answer['mode'], 'extract')
        self.assertEqual(answer['claims'][0]['page'], 2)
        self.assertIn(LINE2, answer['claims'][0]['quote'])
        self.assertEqual(self.data(self.ask('Neptune', page_to=1))['mode'], 'missing')
        self.assertEqual(self.data(self.ask('Tóm tắt trang 2'))['claims'][0]['page'], 2)
        summary = self.data(self.ask('Tóm tắt trang 1 đến trang 2'))
        self.assertEqual([c['page'] for c in summary['claims']], [1, 2])
        self.assertGreaterEqual(self.ask('Trang 3').status_code, 400)
        self.assertGreaterEqual(self.ask('trang 1', page_from=2).status_code, 400)
        self.assertFalse(self.db.scalar(select(SupportTurn).where(SupportTurn.session_id == UUID(self.session['id']))))
        activities = self.db.scalars(select(AIActivity).where(AIActivity.feature == 'study')).all()
        self.assertTrue(activities)
        self.assertNotIn('Neptune', str([a.metrics for a in activities]))

    def test_verified_claims_reject_unrelated_quote_fabricated_key_and_answer_page(self):
        self.upload()
        claim = dict(key='chunk-2', answer='Sao Hải Vương có gió mạnh.', quote='Neptune has powerful winds')
        replies = [claim, dict(claim, quote=LINE1), dict(claim, key='chunk-1'),
                   dict(claim, answer='Đọc thêm trang 99'), dict(claim, answer='Gió mạnh 999 km/h.'), dict(claim, quote='This sentence never appeared')]
        with patch.object(study, 'provider_configured', return_value=True), patch.object(
                study.OpenAICompatibleClient, 'complete', return_value=json.dumps({'claims': replies})) as provider:
            result = self.data(self.ask('Neptune', page_from=2))
            self.assertEqual(result['mode'], 'verified')
            self.assertEqual([c['page'] for c in result['claims']], [2])
            self.assertNotIn('Venus', str(provider.call_args))
            provider.return_value = json.dumps({'claims': replies[1:]})
            self.assertEqual(self.data(self.ask('Neptune'))['mode'], 'missing')
            provider.reset_mock()
            self.assertEqual(self.data(self.ask('xylophone'))['mode'], 'missing')
            provider.assert_not_called()

    def test_docx_section_has_no_invented_page(self):
        word = Document()
        for title, line in [('Mục A', LINE1), ('Mục B', LINE2)]:
            word.add_heading(title, level=1)
            word.add_paragraph(line)
        buf = BytesIO()
        word.save(buf)
        doc = self.upload(buf.getvalue(), 'docx')
        self.assertIn('Mục B', doc['section_titles'])
        self.assertEqual(self.data(self.ask('Neptune', section_title='Mục A'))['mode'], 'missing')
        hit = self.data(self.ask('Neptune', section_title='Mục B'))['claims'][0]
        self.assertIsNone(hit['page'])
        self.assertEqual(hit['section'], 'Mục B')
        self.assertGreaterEqual(self.ask('trang 1').status_code, 400)

    def test_owner_session_and_deletion(self):
        self.upload()
        self.assertEqual(self.ask('Venus', actor=self.teacher).status_code, 404)
        self.assertEqual(self.ask('Venus', actor=self.admin).status_code, 403)
        self.assertEqual(self.client.delete(self.path, headers=self.headers(self.teacher)).status_code, 404)
        self.assertTrue(self.data(self.client.delete(self.path, headers=self.headers(self.student)))['discarded'])
        self.assertGreaterEqual(self.ask('Venus').status_code, 400)

    def test_expiration_and_quota(self):
        doc = self.upload()
        with patch('app.api.v1.study_documents.provider_budget_available', return_value=False):
            self.assertEqual(self.ask('Venus').status_code, 429)
        path = storage.DOCUMENT_ROOT / (doc['id'] + '.json')
        data = json.loads(path.read_text(encoding='utf8'))
        data['expires_at'] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        storage.save_session(data)
        self.assertIn(self.ask('Venus').status_code, (404, 410))
        self.assertFalse(path.exists())

    def test_active_exam_blocks_ask(self):
        self.upload()
        self.attempt(self.student, AttemptStatus.in_progress, number=9)
        self.db.commit()
        self.assertEqual(self.ask('Venus').status_code, 403)

    def test_sse_requests_for_platform_guides_skip_free_chat(self):
        for role in ('student', 'teacher'):
            actor = getattr(self, role)
            session = self.session if role == 'student' else self.start(actor)
            for question in ['Tôi quên mật khẩu thì làm sao?', 'Admin có thể quản lý người dùng không?',
                             'Có chia sẻ màn hình được không?']:
                response = self.client.post(f"/api/v1/support-assistant/sessions/{session['id']}/turns",
                    headers={**self.headers(actor), 'Accept': 'text/event-stream'},
                    json={'client_id': str(uuid4()), 'action': 'message', 'text': question})
                message = self.data(response)['messages'][-1]
                self.assertTrue(message['sources'][0]['id'].startswith(role + '-guide-'))
                self.assertFalse(message['used_provider'])

    def test_guide_questions_are_sourced_with_no_provider(self):
        with patch('app.api.v1.support_assistant.provider_configured', return_value=False), \
                patch('app.api.v1.support_assistant.get_support_provider') as provider:
            for question in ['Tôi quên mật khẩu thì làm sao?', 'Admin có thể quản lý người dùng không?',
                             'Có chia sẻ màn hình được không?']:
                result = self.data(self.act(self.session, 'message', text=question))
                message = result['messages'][-1]
                self.assertFalse(message['used_provider'], question)
                self.assertTrue(message['sources'], question)
                self.assertIn('-guide-', message['sources'][0]['id'])
            provider.assert_not_called()


class ImportTests(TestCase):
    headers = documents.DocumentApiTests.headers
    setUp = documents.DocumentApiTests.setUp
    upload = documents.DocumentApiTests.upload
    document = documents.DocumentApiTests.document
    prepare = documents.DocumentApiTests.prepare
    import_payload = documents.DocumentApiTests.import_payload
    count = documents.DocumentApiTests.count

    def test_approval_is_per_version_and_sources_are_private(self):
        doc = self.document()
        draft = self.import_payload(doc)['questions'][0]
        path = f"{self.base}/documents/{doc['id']}"
        with storage.document_session(doc['id'], self.bank.id, self.teacher.id) as session:
            session['config']['mode'] = 'generate'
            session['questions'][0]['quality_check'] = dict(status='review', flags=['UNSUPPORTED'], grounded=False)
            storage.save_session(session)
        draft.pop('quality_check', None)
        draft['source_page'] = 99
        draft['source_excerpt'] = 'fake excerpt'
        def save(item):
            return self.client.post(path + '/import', json={'questions': [item], 'keep_excerpts': True}, headers=self.headers())
        self.assertGreaterEqual(save(draft).status_code, 400)
        response = self.client.post(path + f"/drafts/{draft['id']}/confirm", json=draft, headers=self.headers())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertGreaterEqual(save(dict(draft, content='Nội dung khác hoàn toàn')).status_code, 400)
        result = save(draft)
        self.assertEqual(result.status_code, 200, result.text)
        url = self.base + '/question-sources'
        rows = self.client.get(url, headers=self.headers()).json()['data']
        self.assertEqual(len(rows), 1)
        record = rows[0]['source']
        self.assertIn('review', record)
        self.assertNotEqual(record['source_page'], 99)
        self.assertNotIn('fake excerpt', record['excerpt'])
        self.assertGreaterEqual(self.client.get(url, headers=self.headers(self.student)).status_code, 400)

    def test_restrict_question_import_to_page_two_and_reopen_same_file(self):
        writer = PdfWriter()
        for line in ('Question 1: First question?\nA. One\nB. Two\nAnswer: A',
                     'Question 2: Second question?\nA. Orange\nB. Apple\nAnswer: B'):
            writer.add_page(PdfReader(BytesIO(documents.pdf_bytes(line))).pages[0])
        buf = BytesIO()
        writer.write(buf)
        content = buf.getvalue()
        doc = self.upload(content, 'pdf').json()['data']
        self.assertEqual(self.prepare(doc['id'], page_from=3).status_code, 422)
        drafts = self.prepare(doc['id'], page_from=2, page_to=2).json()['data']['questions']
        self.assertEqual(len(drafts), 1)
        self.assertEqual(drafts[0]['source_pages'], [2])
        self.assertNotIn('First', drafts[0]['source_excerpt'])
        result = self.client.post(f"{self.base}/documents/{doc['id']}/import",
                                  json={'questions': drafts}, headers=self.headers())
        self.assertEqual(result.status_code, 200, result.text)
        record = self.client.get(self.base + '/question-sources', headers=self.headers()).json()['data'][0]['source']
        self.assertEqual(record['source_pages'], [2])
        self.assertEqual(record['file_sha256'], hashlib.sha256(content).hexdigest())

    def test_default_does_not_retain_text(self):
        doc = self.document()
        result = self.client.post(f"{self.base}/documents/{doc['id']}/import",
                                  json=self.import_payload(doc), headers=self.headers())
        self.assertEqual(result.status_code, 200, result.text)
        rows = self.client.get(self.base + '/question-sources', headers=self.headers()).json()['data']
        self.assertTrue(rows)
        self.assertTrue(all('excerpt' not in r['source'] for r in rows))

    def test_missing_verdict_for_ai_source_requires_review(self):
        doc = self.document()
        draft = self.import_payload(doc)['questions'][0]
        with storage.document_session(doc['id'], self.bank.id, self.teacher.id) as session:
            session['config']['mode'] = 'generate'
            session['questions'][0]['source_chunk_id'] = draft['source_chunk_id'] = 'chunk-1'
            storage.save_session(session)
        path = f"{self.base}/documents/{doc['id']}"
        loaded = self.client.get(path, headers=self.headers()).json()['data']['questions'][0]
        self.assertIn('REVIEW_UNAVAILABLE', loaded['quality_check']['flags'])
        response = self.client.post(path + '/import', json={'questions': [draft]}, headers=self.headers())
        self.assertEqual(response.status_code, 422)
        self.assertIn('xác nhận riêng', response.text)

    def test_page_attribution_for_image_context_crossing_pages(self):
        image = str(uuid4())
        session = dict(id=str(uuid4()), images=[dict(id=image, page=1)], sections=[
            dict(question_key='Q', text='Repeated words first half', page=1, label='Trang 1'),
            dict(question_key='Q', text='second half Repeated words', page=2, label='Trang 2')])
        source = dict(page=1, label='Trang 1', question_key='Q', image_ids=[image])
        with patch.object(storage, 'source_image_path') as mock:
            mock.return_value.read_bytes.return_value = b'png'
            src = storage.generation_sources(session, [source])[0]
        self.assertEqual(storage.citation_location(src, 'second half')[0], [2])
        self.assertEqual(storage.citation_location(src, 'first half second half')[0], [1, 2])
        self.assertEqual(storage.citation_location(src, 'Repeated words')[0], [1, 2])
        with self.assertRaises(DocumentError):
            storage.citation_location(src, 'not present')


class LessonEvidenceTests(TestCase):
    def test_provider_json_and_matching_segment(self):
        transcript = '[0s] HTTP là giao thức. [30s] Sao Hải Vương có gió mạnh.'
        chapter = dict(seconds=30, title='Hành tinh', summary='Gió mạnh', source_excerpt='Sao Hải Vương có gió mạnh')
        content = dict(overview='Bài học về sao Hải Vương.', chapters=[chapter], questions=[])
        self.assertEqual(lessons.validate_content(json.dumps(content), transcript, 60), content)
        chapter['seconds'] = 0
        with self.assertRaises(ValueError):
            lessons.validate_content(content, transcript, 60)
        chapter['seconds'] = 10
        with self.assertRaises(ValueError):
            lessons.validate_content(content, 'Sao Hải Vương có gió mạnh.', 60)


class ProvenanceMigrationTests(TestCase):
    def test_existing_questions_survive_upgrade_and_downgrade(self):
        import runpy
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        from sqlalchemy import create_engine, inspect
        script = Path(__file__).resolve().parents[1] / 'alembic' / 'versions' / '0031_question_sources.py'
        migration = runpy.run_path(str(script))
        engine = create_engine('sqlite://')
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE questions (id INT PRIMARY KEY, content TEXT NOT NULL)")
            conn.exec_driver_sql("INSERT INTO questions (id, content) VALUES (1, 'existing')")
            with Operations.context(MigrationContext.configure(conn)):
                migration['upgrade']()
                self.assertEqual(tuple(conn.exec_driver_sql("SELECT * FROM questions").one()), (1, 'existing', None))
                migration['downgrade']()
            self.assertEqual([c['name'] for c in inspect(conn).get_columns('questions')], ['id', 'content'])
            self.assertEqual(conn.exec_driver_sql("SELECT content FROM questions").scalar_one(), 'existing')
        engine.dispose()
