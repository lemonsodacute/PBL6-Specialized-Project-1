"""Students see and take an exam only when, and as far as, the teacher has opened it."""
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from app.models.entities import AttemptStatus, Exam, ExamStatus, NotebookNote, ProctorEventReceipt
from app.services import proctor_lock
from tests import test_teacher_results as fixtures


class ExamAccessRuleTests(TestCase):
    def setUp(self):
        self.f = fixtures.TeacherResultsTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.db, self.client, self.exam = self.f.db, self.f.client, self.f.exam
        NotebookNote.__table__.create(self.db.get_bind())
        ProctorEventReceipt.__table__.create(self.db.get_bind(), checkfirst=True)
        self.exam.require_camera = False
        self.exam.extra_settings_json = None
        self.db.commit()

    def get(self, path, actor):
        return self.client.get(f'/api/v1{path}', headers=self.f.headers(actor))

    def start(self, actor):
        return self.client.post('/api/v1/attempts', headers=self.f.headers(actor), json={'exam_id': str(self.exam.id)})

    def test_exam_detail_never_gives_students_the_questions(self):
        student = self.get(f'/exams/{self.exam.id}', self.f.waiting).json()['data']
        self.assertEqual(student['questions'], [])
        self.assertEqual(student['questions_count'], 2)
        self.assertEqual(student['settings']['max_attempts'], 3)
        self.assertEqual(len(self.get(f'/exams/{self.exam.id}', self.f.teacher).json()['data']['questions']), 2)
        started = self.start(self.f.waiting)
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(len(started.json()['data']['questions']), 2)

    def test_detail_explains_future_window_before_camera_setup(self):
        self.exam.start_time = datetime.now(timezone.utc) + timedelta(days=1)
        self.exam.end_time = self.exam.start_time + timedelta(minutes=30)
        self.db.commit()
        student = self.get(f'/exams/{self.exam.id}', self.f.waiting).json()['data']
        self.assertIn('Chưa đến giờ thi', student['entry_blocked_reason'])
        self.assertEqual(student['entry_blocked_reason'], self.start(self.f.waiting).json()['error']['message'])

    def test_draft_is_hidden_and_cannot_be_started(self):
        self.exam.status = ExamStatus.draft
        self.db.commit()
        self.assertEqual(self.get(f'/exams/{self.exam.id}', self.f.waiting).status_code, 404)
        self.assertEqual(self.get('/exams', self.f.waiting).json()['data'], [])
        self.assertEqual(len(self.get('/exams', self.f.teacher).json()['data']), 1)
        self.assertEqual(self.start(self.f.waiting).status_code, 403)

    def test_closed_exam_refuses_new_attempts_but_resumes_a_running_one(self):
        self.exam.status = ExamStatus.closed
        self.db.commit()
        refused = self.start(self.f.waiting)
        self.assertEqual((refused.status_code, refused.json()['error']['code']), (403, 'EXAM_NOT_AVAILABLE'))
        self.assertEqual(self.get(f'/exams/{self.exam.id}', self.f.waiting).status_code, 200)
        resumed = self.start(self.f.active)
        self.assertEqual(resumed.json()['data']['id'], str(self.f.progress.id))

    def test_late_start_ends_with_the_exam_and_an_extension_gives_the_time_back(self):
        now = datetime.now(timezone.utc)
        self.exam.start_time, self.exam.end_time = now - timedelta(hours=1), now + timedelta(minutes=10)
        self.db.commit()
        attempt = self.start(self.f.waiting).json()['data']
        self.assertLessEqual(attempt['remaining_seconds'], 600)
        self.assertGreater(attempt['remaining_seconds'], 540)

        def extend(minutes):
            response = self.client.patch(f'/api/v1/exams/{self.exam.id}', headers=self.f.headers(),
                json={'end_time': (now + timedelta(minutes=minutes)).isoformat()})
            self.assertEqual(response.status_code, 200, response.text)
            return self.get(f"/attempts/{attempt['id']}", self.f.waiting).json()['data']['remaining_seconds']
        self.assertAlmostEqual(extend(20), 1200, delta=30)
        # Never more than the configured duration.
        self.assertAlmostEqual(extend(600), 3600, delta=30)

    def test_answers_are_released_after_end_time_only_when_review_is_allowed(self):
        url = f'/attempts/{self.f.submitted.id}/result'
        def view():
            data = self.get(url, self.f.student).json()['data']
            notebook = self.get('/learning/notebook', self.f.student)
            self.assertEqual(notebook.status_code, 200, notebook.text)
            return data['show_answers'], data['questions'][0]['correct_answer'] is not None, bool(notebook.json()['data'])
        self.assertEqual(view(), (False, False, False))
        now = datetime.now(timezone.utc)
        self.exam.start_time, self.exam.end_time = now - timedelta(hours=2), now - timedelta(seconds=1)
        self.db.commit()
        self.assertEqual(view(), (True, True, True))
        self.exam.allow_review = False
        self.db.commit()
        self.assertEqual(view(), (False, False, False))

    def test_unreleased_result_strips_answer_flags_inside_options(self):
        question = self.f.questions[0]
        question.options_json = {'options': [{'id': 'a', 'text': 'A', 'is_correct': True}, {'id': 'b', 'text': 'B'}]}
        self.db.commit()
        data = self.get(f'/attempts/{self.f.submitted.id}/result', self.f.student).json()['data']
        self.assertNotIn('is_correct', str(data['questions'][0]['options_json']))

    def test_questions_cannot_be_added_once_someone_has_started(self):
        base = f'/api/v1/exams/{self.exam.id}/questions'
        single = self.client.post(base, headers=self.f.headers(),
            json={'question_id': str(uuid4()), 'order_index': 9, 'points': 1})
        drawn = self.client.post(base + '/random', headers=self.f.headers(),
            json={'question_bank_id': str(self.f.bank.id), 'count': 1, 'points_each': 1})
        for response in (single, drawn):
            self.assertEqual((response.status_code, response.json()['error']['code']), (409, 'EXAM_HAS_ATTEMPTS'))

    def test_marks_per_question_stay_hidden_while_others_can_still_take_the_exam(self):
        url = f'/attempts/{self.f.submitted.id}/result'
        first = self.get(url, self.f.student).json()['data']
        self.assertTrue(first['marks_hidden'])
        self.assertEqual({(q['is_correct'], q['points_awarded']) for q in first['questions']}, {(None, None)})
        self.assertIsNotNone(first['score'])
        self.assertTrue(self.get(url, self.f.teacher).json()['data']['questions'][0]['is_correct'])
        self.exam.start_time, self.exam.end_time = [datetime.now(timezone.utc) - timedelta(hours=h) for h in (2, 1)]
        self.exam.allow_review = False
        self.db.commit()
        after = self.get(url, self.f.student).json()['data']
        self.assertFalse(after['marks_hidden'])
        self.assertTrue(after['questions'][0]['is_correct'])

    def test_extending_after_answers_are_out_requires_hiding_them(self):
        now = datetime.now(timezone.utc)
        self.exam.start_time, self.exam.end_time = now - timedelta(hours=2), now - timedelta(minutes=1)
        self.db.commit()
        def extend(**extra):
            return self.client.patch(f'/api/v1/exams/{self.exam.id}', headers=self.f.headers(),
                json={'end_time': (now + timedelta(hours=1)).isoformat(), **extra})
        refused = extend()
        self.assertEqual((refused.status_code, refused.json()['error']['code']), (409, 'ANSWERS_RELEASED'))
        self.assertEqual(extend(allow_review=False).status_code, 200)
        self.assertFalse(self.get(f'/attempts/{self.f.submitted.id}/result', self.f.student).json()['data']['show_answers'])
        # Turning review back on is not possible once there are attempts.
        self.assertEqual(self.client.patch(f'/api/v1/exams/{self.exam.id}', headers=self.f.headers(),
            json={'allow_review': True}).status_code, 409)

    def test_a_locked_student_keeps_their_own_time_when_the_exam_is_extended(self):
        now = datetime.now(timezone.utc)
        attempt = self.f.progress
        attempt.started_at = now - timedelta(minutes=5)
        attempt.server_deadline_at = self.exam.end_time = now + timedelta(minutes=5)
        self.exam.start_time = now - timedelta(hours=1)
        self.db.commit()
        with patch.object(proctor_lock, 'warning_count', return_value=3):
            self.exam.violation_auto_lock_threshold = 3
            self.assertTrue(proctor_lock.enforce(self.db, attempt.id))
            self.db.commit()
        self.assertEqual(self.client.patch(f'/api/v1/exams/{self.exam.id}', headers=self.f.headers(),
            json={'end_time': (now + timedelta(hours=2)).isoformat()}).status_code, 200)
        with patch.object(proctor_lock, 'warning_count', return_value=0):
            proctor_lock.reopen(self.db, attempt.id, self.f.teacher)
        # 60 minutes long, 5 used: 55 left, although the old end time left only 5.
        self.assertAlmostEqual((proctor_lock.utc(attempt.server_deadline_at) - now).total_seconds(), 55 * 60, delta=30)
