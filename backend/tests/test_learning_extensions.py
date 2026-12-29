from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4
from unittest import TestSuite
from sqlalchemy import select
from tests.test_teacher_results import TeacherResultsTests
from app.models.entities import (Answer, AttemptStatus, AuditLog, DetectionEvent, NotebookNote, Notification,
                                PracticeSession, ProctoringSession, ReviewRequest, UserSettings, SupportConversation)
from app.services.grading import grade_attempt


class LearningTests(TeacherResultsTests):
    def setUp(self):
        super().setUp()
        for model in (NotebookNote, PracticeSession, ReviewRequest, SupportConversation, Notification, UserSettings):
            model.__table__.create(self.db.get_bind())
        self.exam.extra_settings_json = {'show_answers': True}
        self.questions[1].explanation = 'Only option A is supported by the source.'
        self.db.commit()

    def get(self, path, actor=None):
        return self.client.get('/api/v1/learning'+path, headers=self.headers(actor or self.student))

    def post_learning(self, path, body, actor=None):
        return self.client.post('/api/v1/learning'+path, json=body, headers=self.headers(actor or self.student))

    def appeal(self, actor=None, **extra):
        return self.post_learning('/reviews', {'kind':'GRADE', 'attempt_id':str(self.submitted.id),
            'question_id':str(self.questions[1].id), 'reason':'Please recheck the saved answer and awarded score.', **extra}, actor)

    def decision(self, identifier, actor=None, **extra):
        return self.post_learning(f'/reviews/{identifier}/decision', {'status':'ACCEPTED',
            'response':'Reviewed against the grading criteria.', 'points':0.5, 'expected_points':0, **extra}, actor or self.teacher)

    def event(self, attempt=None):
        attempt = attempt or self.submitted
        session = ProctoringSession(id=uuid4(), attempt_id=attempt.id)
        self.db.add(session); self.db.flush()
        row = DetectionEvent(id=uuid4(), proctoring_session_id=session.id, attempt_id=attempt.id,
            exam_id=attempt.exam_id, student_id=attempt.student_id, event_type='gaze_away',
            message='Nhìn ra ngoài vùng làm bài', source='GAZE', provider='local_gaze',
            metadata_json={'private':'must not leak'}, evidence_json={'internal':'must not leak'})
        self.db.add(row); self.db.commit()
        return row

    def test_learning_notebook_only_wrong_released_own_and_not_locked(self):
        result = self.get('/notebook').json()['data']
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['question_id'], str(self.questions[1].id))
        self.assertEqual(result[0]['correct_answer'], {'correct_option_id':'a'})
        self.assertEqual(self.get('/notebook', self.other).status_code, 403)
        self.assertEqual(self.get('/notebook', self.waiting).json()['data'], [])
        self.exam.allow_review = False; self.db.commit()
        self.assertEqual(self.get('/notebook').json()['data'], [])
        self.exam.allow_review = True; self.exam.extra_settings_json = {'show_answers':False}; self.db.commit()
        self.assertEqual(self.get('/notebook').json()['data'], [])
        detail = self.client.get(f'/api/v1/attempts/{self.submitted.id}/result', headers=self.headers(self.student)).json()['data']
        self.assertIsNone(detail['questions'][1]['explanation'])
        self.exam.extra_settings_json = {'show_answers':True}; self.submitted.status = AttemptStatus.terminated; self.db.commit()
        self.assertEqual(self.get('/notebook').json()['data'], [])

    def test_learning_practice_persists_without_touching_exam_score(self):
        response = self.post_learning('/practice', {'count':10})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()['data']; identifier = data['id']
        self.assertNotIn('correct_answer', data['questions'][0])
        self.assertNotIn('explanation', data['questions'][0])
        result = self.post_learning(f'/practice/{identifier}/submit', {'answers':[{'question_id':str(self.questions[1].id),'selected':['a']}]})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['data']['correct_count'], 1)
        self.db.refresh(self.submitted); self.assertEqual(self.submitted.score, Decimal('1'))
        self.assertEqual(self.get('/practice').json()['data'][0]['correct_count'], 1)
        retry = self.post_learning(f'/practice/{identifier}/submit', {'answers':[]})
        self.assertEqual(retry.json()['data']['correct_count'], 1)
        self.assertEqual(self.get(f'/practice/{identifier}', self.waiting).status_code, 404)

    def test_learning_practice_rechecks_revocation_and_rejects_unknown_questions(self):
        identifier = self.post_learning('/practice', {}).json()['data']['id']
        invalid = self.post_learning(f'/practice/{identifier}/submit', {'answers':[{'question_id':str(uuid4()), 'selected':['a']}]})
        self.assertEqual(invalid.status_code, 422)
        self.exam.extra_settings_json = {'show_answers':False}; self.db.commit()
        self.assertEqual(self.get(f'/practice/{identifier}').status_code, 403)
        self.assertEqual(self.post_learning(f'/practice/{identifier}/submit', {'answers':[]}).status_code, 403)

    def test_learning_notes_mastery_and_owner_check(self):
        path = f'/api/v1/learning/notebook/{self.questions[1].id}'
        body = {'attempt_id':str(self.submitted.id), 'note':'Remember to read the question.', 'mastered':True}
        self.assertEqual(self.client.put(path, json=body, headers=self.headers(self.waiting)).status_code, 403)
        self.assertEqual(self.client.put(path, json=body, headers=self.headers(self.student)).status_code, 200)
        self.assertTrue(self.get('/notebook').json()['data'][0]['mastered'])
        self.assertEqual(self.post_learning('/practice', {}).status_code, 409)

    def test_learning_appeal_decision_updates_score_and_preserves_override(self):
        created = self.appeal(); self.assertEqual(created.status_code, 200, created.text)
        identifier = created.json()['data']['id']
        self.assertEqual(self.appeal().status_code, 409)
        self.assertEqual(self.decision(identifier, self.other).status_code, 404)
        self.assertEqual(self.decision(identifier, self.student).status_code, 403)
        self.assertEqual(self.decision(identifier, points=2).status_code, 422)
        result = self.decision(identifier); self.assertEqual(result.status_code, 200, result.text)
        self.db.refresh(self.submitted); self.assertEqual(self.submitted.score, Decimal('1.50'))
        grade_attempt(self.db, self.submitted); self.db.commit()
        self.assertEqual(self.submitted.score, Decimal('1.50'))
        record = self.get('/reviews').json()['data'][0]
        self.assertEqual(Decimal(record['previous_points']), 0)
        self.assertEqual(Decimal(record['revised_points']), Decimal('0.5'))
        self.assertEqual(self.decision(identifier).status_code, 409)
        self.assertIsNotNone(self.db.scalar(select(AuditLog).where(AuditLog.action == 'learning_review_decided')))

    def test_learning_appeal_ownership_pending_and_conflict(self):
        self.assertEqual(self.appeal(self.waiting).status_code, 404)
        self.assertEqual(self.appeal(question_id=str(uuid4())).status_code, 404)
        answer = Answer(id=uuid4(), attempt_id=self.submitted.id, question_id=self.questions[1].id)
        self.db.add(answer); self.db.commit()
        self.assertEqual(self.appeal().status_code, 409)
        answer.points_awarded = Decimal('0'); self.db.commit()
        identifier = self.appeal().json()['data']['id']
        answer.points_awarded = Decimal('0.25'); self.db.commit()
        self.assertEqual(self.decision(identifier).status_code, 409)
        rejected = self.decision(identifier, status='REJECTED', points=None, expected_points=0.25)
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(self.get('/reviews', self.other).json()['data'], [])

    def test_learning_only_instructor_manages_reviews(self):
        identifier = self.appeal().json()['data']['id']
        self.assertEqual(self.get('/reviews', self.admin).status_code, 403)
        self.assertEqual(self.decision(identifier, self.admin).status_code, 403)
        self.assertEqual(self.get('/reviews', self.teacher).json()['data'][0]['status'], 'PENDING')
        self.assertEqual(self.decision(identifier).status_code, 200)

    def notices(self, actor, kind='proctor_review'):
        response = self.client.get('/api/v1/notifications?type='+kind, headers=self.headers(actor))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data']

    def test_learning_explanation_notification_and_link(self):
        event = self.event()
        body = {'kind':'PROCTOR', 'attempt_id':str(event.attempt_id), 'event_id':str(event.id),
                'reason':'I looked away because the teacher called me.'}
        identifier = self.post_learning('/reviews', body).json()['data']['id']
        self.assertEqual(self.post_learning('/reviews', body).json()['data']['id'], identifier)
        notice, = self.notices(self.teacher)
        self.assertEqual(notice['related_review_id'], identifier)
        self.assertFalse(notice['is_read'])
        self.assertNotIn(body['reason'], notice['message'])
        self.assertEqual(self.notices(self.other), [])
        url = '/reviews?kind=PROCTOR&review_id='+identifier
        self.assertEqual(self.get(url, self.teacher).json()['data'][0]['id'], identifier)
        self.assertEqual(self.get(url, self.other).json()['data'], [])
        self.assertEqual(self.get(url, self.waiting).json()['data'], [])
        self.assertEqual(self.get('/reviews?review_id='+str(uuid4()), self.teacher).json()['data'], [])
        self.assertEqual(self.decision(identifier, expected_event_version=5, points=None).status_code, 409)
        self.assertEqual(self.notices(self.student), [])
        self.assertEqual(self.decision(identifier, expected_event_version=0, points=None).status_code, 200)
        self.assertEqual(self.decision(identifier, expected_event_version=0, points=None).status_code, 409)
        result, = self.notices(self.student)
        self.assertFalse(result['is_read'])
        self.assertEqual(result['related_review_id'], identifier)
        self.assertTrue(self.notices(self.teacher)[0]['is_read'])
        self.assertEqual(self.get(url).json()['data'][0]['status'], 'ACCEPTED')

    def test_learning_appeal_notifications(self):
        identifier = self.appeal().json()['data']['id']
        self.assertEqual(self.notices(self.teacher, 'grade_review')[0]['related_review_id'], identifier)
        self.assertEqual(self.decision(identifier, status='REJECTED', points=None).status_code, 200)
        notice, = self.notices(self.student, 'grade_review')
        self.assertIn('từ chối', notice['title'])
        self.assertEqual(notice['related_review_id'], identifier)

    def test_learning_explanation_scoped_alerts_and_human_dismissal(self):
        event = self.event()
        alerts = self.get('/alerts').json()['data']; self.assertEqual(len(alerts), 1)
        self.assertNotIn('evidence', alerts[0]); self.assertNotIn('metadata', alerts[0])
        self.assertEqual(self.get('/alerts', self.waiting).json()['data'], [])
        body = {'kind':'PROCTOR','attempt_id':str(self.submitted.id),'event_id':str(event.id),'reason':'I looked away because the teacher called me.'}
        self.assertEqual(self.post_learning('/reviews', body, self.waiting).status_code, 404)
        request = self.post_learning('/reviews', body); self.assertEqual(request.status_code, 200, request.text)
        identifier = request.json()['data']['id']
        self.assertEqual(self.decision(identifier, expected_event_version=5, points=None).status_code, 409)
        response = self.decision(identifier, expected_event_version=0, points=None)
        self.assertEqual(response.status_code, 200, response.text)
        self.db.refresh(event); self.assertEqual(event.status, 'DISMISSED'); self.assertEqual(event.review_version, 1)
        self.db.refresh(self.submitted); self.assertEqual(self.submitted.score, Decimal('1'))

    def test_learning_object_correction_requires_accepted_authorized_decision(self):
        event = self.event()
        event.provider, event.event_type, event.source = 'local_yolo', 'object_book', 'OBJECT'
        self.db.commit()
        request = self.post_learning('/reviews', {'kind':'PROCTOR', 'attempt_id':str(event.attempt_id),
            'event_id':str(event.id), 'reason':'The computer screen was in the background.'}).json()['data']
        identifier = request['id']
        body = {'expected_event_version':0, 'correction':'background_screen'}
        self.assertEqual(self.decision(identifier, actor=self.student, **body).status_code, 403)
        self.assertEqual(self.decision(identifier, status='REJECTED', **body).status_code, 422)
        response = self.decision(identifier, **body)
        self.assertEqual(response.status_code, 200, response.text)
        self.db.refresh(event)
        self.assertEqual(len(self.notices(self.student)), 1)
        self.assertEqual((event.status, event.metadata_json['corrected_object']), ('DISMISSED', 'background_screen'))


def load_tests(loader, tests, pattern):
    return TestSuite(LearningTests(name) for name in loader.getTestCaseNames(LearningTests) if name.startswith('test_learning_'))
