from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4
from sqlalchemy import select
from app.models.entities import AttemptStatus, DetectionEvent, AuditLog, Answer, ExamStatus, ExamProctor
from app.services import proctor_lock
from tests import test_proctor_alerts


class ProctorLockTests(TestCase):
    def setUp(self):
        self.h = test_proctor_alerts.ProctorAlertsTests(); self.h.setUp(); self.addCleanup(self.h.doCleanups)
        self.db, self.f = self.h.db, self.h.fixture
        ExamProctor.__table__.create(self.db.bind)
        self.f.exam.violation_auto_lock_threshold = 3
        self.db.commit()

    def event(self, incident=None):
        response = self.h.ingest(self.h.payload(metadata={'incident_id': str(incident or uuid4())}))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data']['event']

    def review(self, event, status):
        return self.h.call('PATCH', f'/events/{event["id"]}/review', json={
            'status': status, 'expected_version': event['review_version'], 'note': 'Đã đối chiếu bằng chứng'})

    def reopen(self, actor=None):
        return self.h.call('POST', f'/sessions/{self.f.progress.id}/reopen', actor=actor, json={'note': 'Cảnh báo nhận nhầm'})

    def test_ai_threshold_locks_on_third_incident_not_each_frame_or_upgrade(self):
        incident = uuid4()
        event = self.event(incident)
        for _ in range(4): self.event(incident)
        self.assertEqual(proctor_lock.warning_count(self.db, self.f.progress.id), 1)
        self.assertEqual(self.f.progress.status, AttemptStatus.in_progress)
        self.event(); event = self.event()
        self.assertEqual(self.f.progress.status, AttemptStatus.terminated)
        self.assertEqual(event['occurrence_count'], 3)
        self.assertEqual(proctor_lock.warning_count(self.db, self.f.progress.id), 3)
        denied = self.h.client.put(f'/api/v1/attempts/{self.f.progress.id}/answers', headers=self.f.headers(self.f.active),
            json={'question_id': str(self.f.questions[0].id), 'answer_content': {'selected_option_id': 'a'}})
        self.assertEqual(denied.status_code, 409)
        self.assertEqual(len(self.db.scalars(select(AuditLog).where(AuditLog.action == 'attempt_locked')).all()), 1)

    def test_dismiss_reopen_preserves_answers_restores_time_and_hides_solution(self):
        self.f.exam.extra_settings_json = {'show_answers': True}
        self.db.add(Answer(id=uuid4(), attempt_id=self.f.progress.id, question_id=self.f.questions[0].id,
            answer_content={'selected_option_id': 'a'})); self.db.commit()
        deadline = proctor_lock.utc(self.f.progress.server_deadline_at)
        for _ in range(3): event = self.event()
        url = f'/attempts/{self.f.progress.id}/timeline'
        timeline = self.h.call('GET', url).json()['data']
        self.assertTrue(timeline['attempt_lock']['locked_by_policy'])
        self.assertFalse(timeline['attempt_lock']['can_reopen'])
        self.assertIn('attempt_locked', [e['kind'] for e in timeline['entries']])
        self.assertNotIn('submitted', [e['kind'] for e in timeline['entries']])
        self.assertIsNone(self.h.call('GET', url+'?simulated=true').json()['data']['attempt_lock'])
        locked = self.h.client.get(f'/api/v1/attempts/{self.f.progress.id}/result', headers=self.f.headers(self.f.active)).json()['data']
        self.assertTrue(locked['attempt_lock']['locked_by_policy'])
        self.assertEqual(locked['questions'], []); self.assertFalse(locked['show_answers'])
        self.assertIsNone(locked['score'])
        self.assertEqual(self.reopen().status_code, 409)
        reviewed = self.review(event, 'DISMISSED').json()['data']
        self.assertTrue(reviewed['attempt_lock']['can_reopen'])
        self.assertTrue(self.h.call('GET', url).json()['data']['attempt_lock']['can_reopen'])
        self.assertEqual(self.reopen(self.f.active).status_code, 403)
        self.assertEqual(self.reopen(self.f.other).status_code, 403)
        future = datetime.now(timezone.utc)+timedelta(minutes=10)
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None): return future
        with patch('app.services.proctor_lock.datetime', Clock):
            response = self.reopen()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.f.progress.status, AttemptStatus.in_progress)
        self.assertIsNone(self.f.progress.submitted_at)
        self.assertAlmostEqual((proctor_lock.utc(self.f.progress.server_deadline_at)-deadline).total_seconds(), 600, delta=3)
        answer = self.db.scalar(select(Answer).where(Answer.attempt_id == self.f.progress.id))
        self.assertEqual(answer.answer_content, {'selected_option_id': 'a'})
        timeline = self.h.call('GET', url).json()['data']
        self.assertFalse(timeline['attempt_lock']['locked_by_policy'])
        self.assertIn('attempt_reopened', [e['kind'] for e in timeline['entries']])
        self.assertIsNone(proctor_lock.latest_lock(self.db, self.f.progress.id))
        self.assertEqual(len(self.db.scalars(select(AuditLog).where(AuditLog.action == 'attempt_reopened')).all()), 1)
        self.assertEqual(self.reopen().status_code, 409)

    def test_confirmed_counts_closed_exam_cannot_reopen_and_new_incident_counts_again(self):
        for _ in range(3): event = self.event()
        confirmed = self.review(event, 'CONFIRMED').json()['data']
        self.assertFalse(confirmed['attempt_lock']['can_reopen'])
        dismissed = self.review(confirmed, 'DISMISSED').json()['data']
        self.f.exam.status = ExamStatus.closed; self.db.commit()
        self.assertEqual(self.reopen().status_code, 409)
        self.f.exam.status = ExamStatus.published; self.db.commit()
        other = self.f.attempt(self.f.active, AttemptStatus.in_progress, number=2); self.db.commit()
        self.assertEqual(self.reopen().status_code, 409)
        other.status = AttemptStatus.submitted; self.db.commit()
        self.assertEqual(self.reopen().status_code, 200)
        new = self.event()
        self.assertNotEqual(new['id'], event['id'])
        self.assertEqual(proctor_lock.warning_count(self.db, self.f.progress.id), 1)

    def test_browser_and_ai_combine_once_and_dismissed_browser_receipts_are_excluded(self):
        self.f.exam.violation_auto_lock_threshold = 2; self.db.commit()
        self.event()
        response = self.h.client.post(f'/api/v1/attempts/{self.f.progress.id}/violations',
            headers=self.f.headers(self.f.active), json={'type': 'tab_switch', 'severity': 'low'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['data']['locked'])
        self.assertEqual(proctor_lock.warning_count(self.db, self.f.progress.id), 2)
        row = self.db.scalar(select(DetectionEvent).where(DetectionEvent.provider == 'browser_signals'))
        reasons = proctor_lock.lock_reasons(self.db, self.f.exam.id, self.f.progress.id)
        self.assertEqual([item['count'] for item in reasons['items']], [1, 1])
        self.assertIn(str(row.id), [item['event_id'] for item in reasons['items']])
        event = self.h.call('GET', f'/events/{row.id}').json()['data']
        self.assertEqual(self.review(event, 'DISMISSED').status_code, 200)
        self.assertEqual(proctor_lock.warning_count(self.db, self.f.progress.id), 1)
        self.assertEqual(self.reopen().status_code, 200)

    def test_lock_reasons_preserve_original_aggregate_and_do_not_leak_to_other_scopes(self):
        for _ in range(3):
            event = self.event()
        path = f'/exams/{self.f.exam.id}/events?attempt_id={self.f.progress.id}'
        info = self.h.call('GET', path + '&status=DISMISSED').json()['meta']['lock_reasons']
        self.assertEqual((info['source'], info['threshold'], info['warning_count']), ('snapshot', 3, 3))
        self.assertEqual([(item['event_id'], item['count']) for item in info['items']], [(event['id'], 3)])
        self.assertIsNone(proctor_lock.lock_reasons(self.db, uuid4(), self.f.progress.id))
        self.assertIsNone(self.h.call('GET', path + '&simulated=true').json()['meta']['lock_reasons'])
        self.assertNotEqual(self.h.call('GET', path, actor=self.f.other).status_code, 200)
        self.assertEqual(self.review(event, 'DISMISSED').status_code, 200)
        self.assertEqual(self.h.call('GET', path).json()['meta']['lock_reasons'], info)
        self.assertEqual(self.reopen().status_code, 200)
        self.assertIsNone(self.h.call('GET', path).json()['meta']['lock_reasons'])

    def test_old_lock_only_reports_matching_totals(self):
        for _ in range(3):
            self.event()
        row = proctor_lock.latest_lock(self.db, self.f.progress.id)
        row.metadata_json = {k: v for k, v in row.metadata_json.items() if k != 'reasons'}
        self.db.commit()
        result = proctor_lock.lock_reasons(self.db, self.f.exam.id, self.f.progress.id)
        self.assertEqual(result['source'], 'reconstructed')
        row.metadata_json = dict(row.metadata_json, warning_count=4)
        self.db.commit()
        result = proctor_lock.lock_reasons(self.db, self.f.exam.id, self.f.progress.id)
        self.assertEqual((result['source'], result['items']), ('unavailable', []))

    def test_acknowledgement_does_not_split_an_ongoing_incident(self):
        incident = uuid4(); event = self.event(incident)
        self.assertEqual(self.review(event, 'REVIEWED').status_code, 200)
        update = self.event(incident)
        self.assertEqual(update['id'], event['id'])
        self.assertEqual(update['status'], 'REVIEWED')
        self.assertEqual(update['occurrence_count'], 1)
        self.assertEqual(proctor_lock.warning_count(self.db, self.f.progress.id), 1)

    def test_unset_threshold_and_simulation_do_not_lock(self):
        self.f.exam.violation_auto_lock_threshold = None; self.db.commit()
        for _ in range(4): self.event()
        self.assertEqual(self.f.progress.status, AttemptStatus.in_progress)
        self.db.query(DetectionEvent).update({'is_simulated': True}); self.db.commit()
        self.f.exam.violation_auto_lock_threshold = 1; self.db.commit()
        self.assertFalse(proctor_lock.enforce(self.db, self.f.progress.id))
        self.assertEqual(proctor_lock.warning_count(self.db, self.f.progress.id), 0)
