"""Regression checks for teacher-controlled edits and bounded retries."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from app.services.question_document_extract import DocumentError
from app.services.question_generation import OpenAICompatibleQuestionProvider
from app.services.question_quality import QualityDrafts


class RevisionTests(TestCase):
    def setUp(self):
        self.source = dict(id='s1', text='Mỗi đơn phải gửi trước hạn ít nhất 24 giờ. Chỉ được gia hạn một lần.',
                           label='Quy định', page=2, images=[])
        self.question = dict(content='An gửi đơn trước đúng 24 giờ. An có đáp ứng điều kiện về thời gian không?',
                             source_chunk_id='s1', source_excerpt=self.source['text'],
                             options=['Có', 'Không', 'Cần đặt cọc', 'Chưa xác định'], answers=['Có'],
                             explanation='Thời hạn tối thiểu là 24 giờ.', image_ids=[])
        self.draft = dict(self.question, id=str(uuid4()), type='mcq_single', difficulty='medium',
                          topic=None, default_points=1, images=[], quality_check={'flags': ['AMBIGUOUS']})
        self.config = dict(question_type='mcq_single', difficulty='medium', preserve_stem=True)
        self.provider = OpenAICompatibleQuestionProvider(SimpleNamespace(QUESTION_GENERATION_TIMEOUT=30,
            QUESTION_GENERATION_SUPPORTS_VISION=False, QUESTION_GENERATION_MODEL='example',
            QUESTION_GENERATION_API_KEY='local-fixture', QUESTION_GENERATION_BASE_URL='https://example.org/v1'))

    def test_invalid_or_changed_rewrite_is_never_saved(self):
        for delta, code in [({'source_excerpt': 'Nguồn không tồn tại'}, 'UNGROUNDED_GENERATION'),
                            ({'answers': ['A']}, 'INVALID_GENERATION'),
                            ({'content': self.question['content'].replace('24', '36')}, 'DRAFT_STEM_CHANGED')]:
            payload = json.dumps({'questions': [{**self.question, **delta}]})
            with self.subTest(code=code), patch('app.services.question_generation.OpenAICompatibleClient') as client:
                client.return_value.complete.return_value = payload
                with self.assertRaises(DocumentError) as error:
                    self.provider.improve(draft=self.draft, source=self.source, config=self.config, excluded=[])
                self.assertEqual(error.exception.code, code)
                self.assertEqual(client.return_value.complete.call_count, 2)

    def test_automated_repair_cannot_substitute_an_unverified_or_unrequested_stem(self):
        import time
        original = QualityDrafts([self.draft], {})
        for flags, changed in [(['REVIEW_UNAVAILABLE'], False), ([], True)]:
            candidate = self.question.copy()
            if changed:
                candidate['content'] = 'Giảng viên có được thay đổi lịch công tác hay không?'
            def review(rows, **kwargs):
                rows[0]['quality_check'] = dict(status='review' if flags else 'pass', grounded=None if flags else True, flags=flags)
                return rows
            with self.subTest(flags=flags), patch('app.services.question_generation.OpenAICompatibleClient') as client, \
                    patch('app.services.question_generation.review_drafts', side_effect=review):
                client.return_value.complete.return_value = json.dumps({'questions': [candidate]})
                checked = self.provider._repair_flagged(original, sources=[self.source], requirements={'s1':1},
                    config={**self.config, 'custom_instructions':'Hỏi về thời gian.'}, excluded=[], vision=False,
                    deadline=time.monotonic()+30)
                self.assertIs(checked, original)

    def test_guided_edits_cannot_drop_a_requested_context(self):
        author = 'Tình huống của nhóm Sương Mai.'
        updated = {**self.draft, 'content': author + ' ' + self.draft['content']}
        with patch('app.services.question_generation.OpenAICompatibleClient') as client:
            client.return_value.complete.return_value = json.dumps({'questions': [self.question]})
            with self.assertRaises(DocumentError) as error:
                self.provider.improve(draft=updated, source=self.source, excluded=[],
                    config={**self.config, 'preserve_stem': False},
                    instruction='Giữ tên nhóm và sửa phương án nhiễu.')
            self.assertEqual(error.exception.code, 'DRAFT_STEM_CHANGED')
            self.assertEqual(client.return_value.complete.call_count, 2)

    def test_remaining_duration_is_not_the_end_time(self):
        from app.services.question_generation import _missed_task_change
        old = 'An đến muộn 10 phút. An trả phòng lúc mấy giờ?'
        guide = 'Hỏi còn được dùng phòng bao nhiêu phút.'
        self.assertTrue(_missed_task_change(old, old, guide))
        self.assertFalse(_missed_task_change(old, 'An còn bao nhiêu phút?', guide))
        self.assertFalse(_missed_task_change(old, old, 'Chỉ sửa các phương án nhiễu.'))
