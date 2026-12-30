from datetime import datetime, timedelta, timezone
from unittest import TestCase
from sqlalchemy import event
from tests import test_teacher_results as fixtures


class MonitorSessionsTests(TestCase):
    def setUp(self):
        self.fixture = fixtures.TeacherResultsTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def request(self, actor=None, **params):
        f = self.fixture
        return f.client.get('/api/v1/attempts', params={'exam_id': str(f.exam.id), **params}, headers=f.headers(actor))

    def test_compact_roster_skips_answer_queries_and_preserves_full_response(self):
        queries = []
        def record(_connection, _cursor, statement, *_args):
            queries.append(statement.lower())
        engine = self.fixture.db.bind
        event.listen(engine, 'before_cursor_execute', record)
        self.addCleanup(event.remove, engine, 'before_cursor_execute', record)
        full = self.request(sort='name')
        self.assertEqual(full.status_code, 200, full.text)
        full_count = len(queries)
        self.assertTrue(any('from answers' in query for query in queries))
        self.assertIn('answers', full.json()['data'][0])
        queries.clear()
        compact = self.request(compact=True, sort='name')
        self.assertEqual(compact.status_code, 200, compact.text)
        self.assertEqual([(row['id'], row['status'], row['student']['id']) for row in compact.json()['data']],
                         [(row['id'], row['status'], row['student']['id']) for row in full.json()['data']])
        self.assertTrue(all(set(row) == {'id', 'status', 'student', 'camera_input', 'started_at', 'locked_by_policy'} for row in compact.json()['data']))
        self.assertFalse(any('from answers' in query for query in queries))
        self.assertLess(len(queries), full_count)
        print(f'Compact monitor SQL statements: {full_count} -> {len(queries)}')

    def test_compact_roster_keeps_authorization_search_status_and_pagination(self):
        f = self.fixture
        self.assertEqual(self.request(f.other, compact=True).status_code, 404)
        self.assertEqual(self.request(f.active, compact=True).status_code, 403)
        response = self.request(compact=True, status='in_progress', q=f.active.full_name, sort='name', limit=1)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['meta']['total'], 1)
        self.assertEqual(response.json()['data'][0]['id'], str(f.progress.id))
        self.assertEqual(self.request(compact=True, status='in_progress', limit=1, page=2).json()['data'], [])
        self.assertEqual(self.request(compact=True, q='no matching student').json()['data'], [])

    def test_expired_attempt_is_not_reported_as_a_live_camera(self):
        f = self.fixture
        f.progress.server_deadline_at = datetime.now(timezone.utc) - timedelta(seconds=10)
        f.db.commit()
        response = self.request(compact=True, status='in_progress')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['data'], [])
