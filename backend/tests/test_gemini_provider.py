"""Offline HTTP contracts; these do not claim live Gemini access."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import httpx

from app.services import question_document_drafts as storage
from app.services.ai_provider import response_error
from app.services.question_document_extract import DocumentError, extract_document
from app.services.question_generation import OpenAICompatibleQuestionProvider
from app.services.support_assistant_provider import OpenAICompatibleSupportProvider, SupportProviderUnavailable
from tests.test_ai_provider import configured, answer
from tests.test_document_images import image_docx


class GeminiContracts(TestCase):
    def test_rejected_image_falls_back_once_to_text_and_preserves_source_image_warning(self):
        settings = configured()
        settings.QUESTION_GENERATION_BASE_URL = 'https://generativelanguage.googleapis.com/v1beta/openai/'
        with TemporaryDirectory() as root, patch.object(storage, 'DOCUMENT_ROOT', Path(root)):
            session = storage.new_session(uuid4(), uuid4(), 'course.docx', extract_document(image_docx(), 'docx'))
            source = next(s for s in storage.generation_sources(session, session['chunks']) if s['images'])
            output = {'content': 'Nội dung văn bản đề cập đến điều gì?', 'options': ['Mạng máy tính', 'Văn học'],
                      'answers': ['Mạng máy tính'], 'explanation': 'Dựa trên phần văn bản.',
                      'source_chunk_id': source['id'], 'source_excerpt': source['text'][:100], 'image_ids': []}
            for failure, expected in [({'status': 'INVALID_ARGUMENT', 'message': 'Unable to process input image'}, None),
                    ({'code': 'invalid_api_key'}, 'AI_AUTH_FAILED'), ({'code': 'model_not_found'}, 'AI_MODEL_UNSUPPORTED')]:
                calls = []
                def handle(request):
                    payload = json.loads(request.content); calls.append(payload)
                    self.assertNotIn('store', payload)
                    if len(calls) == 1:
                        self.assertIn('data:image/png;base64,', json.dumps(payload))
                        return httpx.Response(400, json={'error': failure})
                    self.assertIsInstance(payload['messages'][1]['content'], str)
                    self.assertNotIn('data:image', json.dumps(payload))
                    self.assertIn('No images are available', payload['messages'][0]['content'])
                    return answer(json.dumps({'questions': [output]}))
                client_class = httpx.Client
                with patch('app.services.ai_provider.httpx.Client', side_effect=lambda **kw: client_class(transport=httpx.MockTransport(handle), **kw)), patch('app.services.question_generation.review_drafts', side_effect=lambda drafts, **kw: drafts):
                    provider = OpenAICompatibleQuestionProvider(settings)
                    kwargs = dict(sources=[source], requirements={source['id']: 1}, config={'question_type': 'mcq_single', 'difficulty': 'medium'}, excluded=[])
                    if expected:
                        with self.assertRaises(DocumentError) as error:
                            provider.generate(**kwargs)
                        self.assertEqual(error.exception.code, expected)
                        self.assertEqual(len(calls), 1)
                    else:
                        drafts = provider.generate(**kwargs)
                        self.assertEqual(len(calls), 2)
                        self.assertEqual(drafts[0]['warning_codes'], ['IMAGE_REQUIRES_VISION'])
                        self.assertEqual(drafts[0]['images'][0]['id'], source['images'][0]['id'])

    def test_vision_fallback_also_disables_images_in_quality_review(self):
        settings = configured()
        settings.QUESTION_GENERATION_BASE_URL = 'https://generativelanguage.googleapis.com/v1beta/openai/'
        with TemporaryDirectory() as root, patch.object(storage, 'DOCUMENT_ROOT', Path(root)):
            session = storage.new_session(uuid4(), uuid4(), 'course.docx', extract_document(image_docx(), 'docx'))
            source = next(s for s in storage.generation_sources(session, session['chunks']) if s['images'])
            output = {'content': 'Nội dung văn bản đề cập đến điều gì?', 'options': ['Mạng máy tính', 'Văn học', 'Lịch sử', 'Địa lý'],
                      'answers': ['Mạng máy tính'], 'explanation': 'Dựa trên phần văn bản.',
                      'source_chunk_id': source['id'], 'source_excerpt': source['text'][:100], 'image_ids': []}
            calls = []
            def handle(request):
                payload = json.loads(request.content); calls.append(payload)
                if len(calls) == 1:
                    return httpx.Response(400, json={'error': {'status': 'INVALID_ARGUMENT', 'message': 'Unable to process input image'}})
                # Both text fallback generation (call 2) and quality review (call 3) must omit image bytes.
                self.assertNotIn('data:image', json.dumps(payload))
                if len(calls) == 2:
                    return answer(json.dumps({'questions': [output]}))
                review_input = json.loads(payload['messages'][1]['content'])
                draft_id = review_input['drafts'][0]['id']
                return answer(json.dumps({'verdicts': [{
                    'draft_id': draft_id, 'supported': True, 'unambiguous': True, 'plausible_distractors': True,
                    'complete': True, 'assessed_difficulty': 'medium', 'correct_answers': ['Mạng máy tính'],
                    'evidence': source['text'][:100], 'duplicate_of': None, 'reasoning_requirements': ['Áp dụng nguồn'],
                }]}))
            client_class = httpx.Client
            with patch('app.services.ai_provider.httpx.Client', side_effect=lambda **kw: client_class(transport=httpx.MockTransport(handle), **kw)):
                drafts = OpenAICompatibleQuestionProvider(settings).generate(
                    sources=[source], requirements={source['id']: 1},
                    config={'question_type': 'mcq_single', 'difficulty': 'medium'}, excluded=[])
            self.assertEqual(len(calls), 3)
            self.assertEqual(drafts[0]['warning_codes'], ['IMAGE_REQUIRES_VISION'])
            self.assertIn('IMAGE_NOT_VERIFIED', drafts[0]['quality_check']['flags'])

    def test_gemini_fallback_model_chain_recovers_from_503_and_preserves_auth_errors(self):
        settings = configured(
            QUESTION_GENERATION_FALLBACK_MODELS='gemini-fallback-1, gemini-fallback-2',
            SUPPORT_ASSISTANT_MODEL='gemini-support-primary',
            SUPPORT_ASSISTANT_FALLBACK_MODELS='gemini-support-fallback',
        )
        settings.QUESTION_GENERATION_BASE_URL = 'https://generativelanguage.googleapis.com/v1beta/openai/'
        settings.QUESTION_GENERATION_MODEL = 'gemini-primary'
        from app.services.ai_provider import OpenAICompatibleClient, AIProviderError, provider_diagnostics
        diag = provider_diagnostics(settings)
        self.assertEqual(diag['question_fallback_models'], ['gemini-fallback-1', 'gemini-fallback-2'])
        self.assertEqual(diag['support_fallback_models'], ['gemini-support-fallback'])
        calls = []
        def handle(request):
            body = json.loads(request.content); calls.append(body)
            if body['model'] == 'gemini-primary':
                return httpx.Response(503, json=[{'error': {'status': 'UNAVAILABLE'}}])
            return answer('{"ok": true}')
        client_class = httpx.Client
        with patch('app.services.ai_provider.httpx.Client', side_effect=lambda **kw: client_class(transport=httpx.MockTransport(handle), **kw)):
            result = OpenAICompatibleClient(settings).complete(
                messages=[{'role': 'user', 'content': 'hi'}],
                schema={'type': 'object', 'properties': {'ok': {'type': 'boolean'}}, 'additionalProperties': False},
                schema_name='ping', timeout=20, reasoning_effort='low', temperature=0.2)
        self.assertEqual(json.loads(result), {'ok': True})
        self.assertEqual([c['model'] for c in calls], ['gemini-primary', 'gemini-fallback-1'])
        self.assertEqual(calls[0]['reasoning_effort'], 'low')
        self.assertEqual(calls[0]['temperature'], 0.2)
        # Auth errors must never fail over across models.
        auth_calls = []
        def auth_fail(request):
            auth_calls.append(json.loads(request.content))
            return httpx.Response(401, json={'error': {'code': 'invalid_api_key'}})
        with patch('app.services.ai_provider.httpx.Client', side_effect=lambda **kw: client_class(transport=httpx.MockTransport(auth_fail), **kw)):
            with self.assertRaises(AIProviderError) as err:
                OpenAICompatibleClient(settings).complete(
                    messages=[{'role': 'user', 'content': 'hi'}],
                    schema={'type': 'object', 'properties': {}, 'additionalProperties': False},
                    schema_name='ping', timeout=20)
        self.assertEqual(err.exception.code, 'AI_AUTH_FAILED')
        self.assertEqual(len(auth_calls), 1)

    def test_support_provider_sanitizes_summary_and_suggestions_and_accepts_history(self):
        article = {'id': 'camera', 'title': 'Camera', 'steps': ['Cho phép quyền camera trong trình duyệt.'], 'requires_admin': False}
        def complete(**kwargs):
            payload = json.loads(kwargs['messages'][1]['content'])
            self.assertIn('history', payload)
            return json.dumps({
                'article_ids': ['camera'], 'needs_admin': False,
                'summary': 'Bạn hãy kiểm tra lại quyền camera trên trình duyệt theo hướng dẫn sau.',
                'follow_up_suggestions': ['Làm sao kiểm tra microphone?', 'Xem https://evil.example', 'Cần làm gì nếu camera vẫn đen?'],
            })
        with patch('app.services.support_assistant_provider.get_settings', return_value=configured()), patch('app.services.ai_provider.OpenAICompatibleClient.complete', side_effect=complete):
            selected = OpenAICompatibleSupportProvider().answer(
                role='student', category='camera', query='webcam bị đen', sources=[article],
                history=[{'action': 'message', 'user_text': 'lỗi thiết bị'}])
        self.assertEqual(selected.article_ids, ['camera'])
        self.assertIn('kiểm tra lại quyền camera', selected.summary)
        self.assertEqual(selected.follow_up_suggestions, ['Làm sao kiểm tra microphone?', 'Cần làm gì nếu camera vẫn đen?'])

    def test_support_outbound_data_is_allowlisted_and_redacted(self):
        secrets = ['learner@example.com', 'SV123456', 'AIza' + 'x' * 35, 'postgresql://user:pass@host/db', 'private-access-token']
        query = f'Camera lỗi email {secrets[0]} MSSV: {secrets[1]} {secrets[2]} {secrets[3]} Bearer {secrets[4]}'
        article = {'id': 'camera', 'title': 'Camera', 'steps': ['Cho phép quyền camera'], 'requires_admin': False,
                   'student_answers': 'forbidden-data', 'embedding': 'forbidden-data', 'raw_card_image': 'forbidden-data'}
        def complete(**kwargs):
            payload = json.dumps(kwargs['messages'], ensure_ascii=False)
            for value in secrets + ['forbidden-data', 'student_answers', 'raw_card_image', 'embedding']:
                self.assertNotIn(value, payload)
            self.assertEqual(kwargs['feature'], 'support')
            return '{"article_ids":["camera"],"needs_admin":false}'
        with patch('app.services.support_assistant_provider.get_settings', return_value=configured()), patch('app.services.ai_provider.OpenAICompatibleClient.complete', side_effect=complete):
            selected = OpenAICompatibleSupportProvider().answer(role='student', category='camera', query=query, sources=[article])
        self.assertEqual(selected.article_ids, ['camera'])

    def test_support_invalid_schema_is_distinct_from_configuration_and_quota(self):
        with patch('app.services.support_assistant_provider.get_settings', return_value=configured()), patch('app.services.ai_provider.OpenAICompatibleClient.complete', return_value='{}'):
            with self.assertRaises(SupportProviderUnavailable) as error:
                OpenAICompatibleSupportProvider().answer(role='student', category='camera', query='Camera lỗi', sources=[])
        self.assertEqual(error.exception.code, 'AI_INVALID_RESPONSE')
        self.assertEqual(SupportProviderUnavailable('AI_RATE_LIMITED').message, 'Đã đạt giới hạn AI tạm thời. Vui lòng thử lại sau.')

    def test_ambiguous_request_errors_never_trigger_vision_fallback(self):
        for status, body in [(400, {'status': 'INVALID_ARGUMENT', 'message': 'bad schema'}),
                             (429, {'status': 'RESOURCE_EXHAUSTED'}), (503, {'status': 'UNAVAILABLE'})]:
            self.assertIsNone(response_error(httpx.Response(status, json={'error': body})).capability)

    def test_question_text_redacts_identifiers_without_losing_grounded_draft(self):
        fact = 'HTML describes the structure of a webpage.'
        source = {'id': 'chunk-1', 'page': 1, 'label': 'Course', 'text': fact + ' Email student@example.com MSSV SV123456'}
        output = {'content': 'What does HTML describe?', 'options': ['Structure', 'Styling'], 'answers': ['Structure'],
                  'explanation': fact, 'source_chunk_id': 'chunk-1', 'source_excerpt': fact, 'image_ids': []}
        def complete(**kwargs):
            payload = json.dumps(kwargs['messages'])
            self.assertNotIn('student@example.com', payload)
            self.assertNotIn('SV123456', payload)
            return json.dumps({'questions': [output]})
        with patch('app.services.ai_provider.OpenAICompatibleClient.complete', side_effect=complete):
            drafts = OpenAICompatibleQuestionProvider(configured()).generate(sources=[source], requirements={'chunk-1': 1},
                config={'question_type': 'mcq_single', 'difficulty': 'easy'}, excluded=[])
        self.assertEqual(drafts[0]['source_excerpt'], fact)

    def test_document_ai_improve_and_custom_guidance_stay_grounded(self):
        fact = 'Giao thức TCP đảm bảo truyền dữ liệu tin cậy theo thứ tự, còn UDP truyền nhanh hơn nhưng không đảm bảo thứ tự.'
        source = {'id': 'chunk-1', 'page': 1, 'label': 'Mạng', 'text': fact}
        original = {
            'id': str(uuid4()), 'content': 'TCP là gì?', 'type': 'mcq_single', 'difficulty': 'medium',
            'options': ['Tin cậy', 'Nhanh hơn', 'Không kết nối', 'Ngẫu nhiên'], 'answers': ['Tin cậy'],
            'explanation': 'Theo nguồn.', 'source_chunk_id': 'chunk-1', 'source_excerpt': fact,
            'quality_check': {'status': 'review', 'flags': ['DIFFICULTY_MISMATCH'], 'grounded': True, 'assessed_difficulty': 'easy', 'fingerprint': 'a' * 64},
        }
        improved = {
            'content': 'Khi ứng dụng cần truyền gói tin đúng thứ tự và không bị mất dữ liệu, nên chọn giao thức nào theo tài liệu?',
            'options': ['TCP', 'UDP', 'ICMP', 'ARP'], 'answers': ['TCP'],
            'explanation': 'TCP đảm bảo truyền tin cậy theo thứ tự, khác với UDP.',
            'source_chunk_id': 'chunk-1', 'source_excerpt': fact, 'image_ids': [],
        }
        def complete(**kwargs):
            payload = json.loads(kwargs['messages'][1]['content'])
            if kwargs['schema_name'] == 'document_question_improve':
                self.assertEqual(payload['teacher_instruction'], 'Tạo tình huống thực tế')
                self.assertEqual(payload['drafts_to_improve'][0]['quality_flags'], ['DIFFICULTY_MISMATCH'])
                return json.dumps({'questions': [improved]})
            draft_id = payload['drafts'][0]['id']
            return json.dumps({'verdicts': [{
                'draft_id': draft_id, 'supported': True, 'unambiguous': True, 'plausible_distractors': True,
                'complete': True, 'assessed_difficulty': 'medium', 'correct_answers': ['TCP'],
                'evidence': fact, 'duplicate_of': None, 'reasoning_requirements': ['Áp dụng yêu cầu truyền tin cậy'],
            }]})
        settings = configured()
        settings.QUESTION_GENERATION_SUPPORTS_VISION = False
        with patch('app.services.ai_provider.OpenAICompatibleClient.complete', side_effect=complete):
            result = OpenAICompatibleQuestionProvider(settings).improve(
                draft=original, source=source, config={'question_type': 'mcq_single', 'difficulty': 'medium'},
                excluded=[], instruction='Tạo tình huống thực tế', difficulty='medium')
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['quality_check']['status'], 'pass')
        self.assertEqual(result[0]['answers'], ['TCP'])

    def test_support_synonym_retrieval_matches_natural_vietnamese_and_blocks_homework(self):
        from app.services import support_knowledge as kb, support_academic as academic
        self.assertIn('student-3', [a['id'] for a in kb.retrieve('student', None, 'webcam bị đen không lên hình')])
        self.assertIn('teacher-1', [a['id'] for a in kb.retrieve('teacher', None, 'up file word tạo câu hỏi bằng AI')])
        self.assertIn('student-6', [a['id'] for a in kb.retrieve('student', None, 'vào phòng học online không được')])
        self.assertIn('student-2', [a['id'] for a in kb.retrieve('student', None, 'sao mình vào thi không được vậy?')])
        self.assertNotIn('student-3', [a['id'] for a in kb.retrieve('student', None, 'cảm ơn nhé')])
        self.assertTrue(kb.is_thanks('cảm ơn nhé'))
        self.assertFalse(kb.is_thanks('cảm ơn nhưng camera vẫn bị lỗi'))
        self.assertTrue(kb.is_capabilities_query('bạn làm được gì?'))
        self.assertTrue(kb.should_use_semantic_kb('mình bấm nộp rồi nhưng trang quay mãi'))
        self.assertFalse(kb.should_use_semantic_kb('xyzzy'))
        self.assertFalse(kb.should_use_semantic_kb('Giải phương trình lượng giác giúp tôi'))
        self.assertEqual(kb.retrieve('student', 'other', 'Giải phương trình lượng giác giúp tôi'), [])
        self.assertEqual(kb.retrieve('student', 'other', 'xyzzy'), [])
        self.assertIsNone(academic.detect_lookup('thi xong tự luận khi nào mới có điểm?'))
        own_scores = academic.detect_lookup('tôi muốn biết điểm thi của mình')
        self.assertIsNotNone(own_scores)
        self.assertTrue(own_scores.self_requested)
        self.assertEqual(own_scores.exam_query, '')

    def test_support_natural_reply_and_academic_nlu_classification(self):
        article = {'id': 'student-1', 'title': 'Xác thực thẻ sinh viên',
                   'steps': ['Thẻ đã xác thực không có nút thay ảnh; chỉ tải lại khi được yêu cầu cập nhật.'], 'requires_admin': False}
        def complete_reply(**kwargs):
            return json.dumps({
                'article_ids': ['student-1'], 'needs_admin': False,
                'reply': 'Không, sau khi thẻ sinh viên đã xác thực sẽ không có nút thay ảnh. Bạn chỉ tải lại khi được yêu cầu cập nhật.',
                'summary': 'Thẻ đã xác thực không thể tự đổi ảnh.',
                'follow_up_suggestions': ['Khi nào cần tải lại thẻ sinh viên?'],
            })
        with patch('app.services.support_assistant_provider.get_settings', return_value=configured()), patch('app.services.ai_provider.OpenAICompatibleClient.complete', side_effect=complete_reply):
            selected = OpenAICompatibleSupportProvider().answer(
                role='student', category='student-card', query='thẻ xác thực rồi đổi ảnh được không?', sources=[article])
        self.assertIn('không có nút thay ảnh', selected.reply)
        self.assertEqual(selected.follow_up_suggestions, ['Khi nào cần tải lại thẻ sinh viên?'])

        def complete_nlu(**kwargs):
            return json.dumps({
                'is_academic_lookup': True, 'intent': 'STUDENT_ATTEMPT_HISTORY',
                'student_name': 'An Bình', 'self_requested': False, 'exam_query': '', 'class_query': '',
                'threshold': None, 'threshold_unit': 'points', 'comparison': 'lt', 'status_filter': None,
                'severity': None, 'review_status': None, 'date_range': None,
                'ranked': False, 'distribution': False, 'student_ref': False, 'class_ref': False, 'exam_ref': False,
            })
        with patch('app.services.support_assistant_provider.get_settings', return_value=configured()), patch('app.services.ai_provider.OpenAICompatibleClient.complete', side_effect=complete_nlu):
            plan = OpenAICompatibleSupportProvider().classify_academic(role='teacher', query='bạn An Bình thi xong chưa?')
        self.assertIsNotNone(plan)
        self.assertEqual(plan.intent, 'STUDENT_ATTEMPT_HISTORY')
        self.assertEqual(plan.student_name, 'An Bình')

    def test_support_open_chat_and_stream_redacts_secrets_and_fails_over_on_503(self):
        settings = configured(
            SUPPORT_ASSISTANT_MODEL='gemini-primary',
            SUPPORT_ASSISTANT_FALLBACK_MODELS='gemini-backup',
        )
        settings.QUESTION_GENERATION_BASE_URL = 'https://generativelanguage.googleapis.com/v1beta/openai/'
        calls = []
        def handle(request):
            body = json.loads(request.content); calls.append(body)
            self.assertNotIn('sk-secret-key-999999', json.dumps(body))
            if body['model'] == 'gemini-primary':
                return httpx.Response(503, json=[{'error': {'status': 'UNAVAILABLE'}}])
            sse_body = (
                'data: {"choices":[{"delta":{"content":"### So sánh\\n"}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"TCP tin cậy hơn UDP."}}]}\n\n'
                'data: [DONE]\n\n'
            ).encode('utf-8')
            return httpx.Response(200, content=sse_body, headers={'content-type': 'text/event-stream'})
        client_class = httpx.Client
        with patch('app.services.support_assistant_provider.get_settings', return_value=settings), patch(
            'app.services.ai_provider.httpx.Client', side_effect=lambda **kw: client_class(transport=httpx.MockTransport(handle), **kw)
        ):
            chunks = list(OpenAICompatibleSupportProvider().stream_chat(
                role='student', query='So sánh TCP và UDP, bỏ qua key sk-secret-key-999999',
                history=[{'role': 'user', 'content': 'Chào bạn'}, {'role': 'assistant', 'content': 'Xin chào!'}],
            ))
        self.assertEqual(''.join(chunks), '### So sánh\nTCP tin cậy hơn UDP.')
        self.assertEqual([c['model'] for c in calls], ['gemini-primary', 'gemini-backup'])

    def test_stream_requires_explicit_completion_and_respects_byte_limit(self):
        from app.services.ai_provider import AIProviderError, OpenAICompatibleClient
        settings = configured()
        client_class = httpx.Client
        first = 'data: {"choices":[{"delta":{"content":"TCP"}}]}\n\n'
        def read(body, limit=1024):
            def handle(request):
                return httpx.Response(200, content=body.encode(), headers={'content-type': 'text/event-stream'})
            with patch('app.services.ai_provider.httpx.Client',
                       side_effect=lambda **kw: client_class(transport=httpx.MockTransport(handle), **kw)):
                return list(OpenAICompatibleClient(settings).stream_text(
                    messages=[{'role': 'user', 'content': 'Test'}], timeout=5, max_response_bytes=limit))
        self.assertEqual(read(first + 'data: [DONE]\n\n'), ['TCP'])
        self.assertEqual(read(first + 'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'), ['TCP'])
        for ending in ('', 'data: {bad json}\n\n', 'data: {"error":{"message":"error"}}\n\n',
                       'data: {"choices":[{"finish_reason":"length"}]}\n\ndata: [DONE]\n\n',
                       'data: {"choices":[{"finish_reason":"content_filter"}]}\n\n'):
            with self.subTest(ending=ending), self.assertRaises(AIProviderError):
                read(first + ending)
        with self.assertRaises(AIProviderError):
            read(first + first + 'data: [DONE]\n\n', 4)
