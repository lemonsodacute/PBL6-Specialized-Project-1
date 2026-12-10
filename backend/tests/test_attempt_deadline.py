from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import create_autospec, patch
from uuid import uuid4

from sqlalchemy.orm import Session

from app.models.entities import AttemptStatus, ExamAttempt
from app.services.attempts import finalize_expired_attempt


class AttemptDeadlineTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.session = create_autospec(Session, instance=True)
        self.attempt = ExamAttempt(id=uuid4(), exam_id=uuid4(), student_id=uuid4(),
                                   status=AttemptStatus.in_progress, server_deadline_at=self.now)

    def test_equal_deadline_is_still_writable_for_utc_and_legacy_timestamps(self):
        for deadline in (self.now, self.now.replace(tzinfo=None), self.now + timedelta(microseconds=1)):
            with self.subTest(deadline=deadline):
                self.attempt.server_deadline_at = deadline
                self.assertFalse(finalize_expired_attempt(self.session, self.attempt, self.now))
                self.assertEqual(self.attempt.status, AttemptStatus.in_progress)
                self.assertIsNone(self.attempt.submitted_at)
                self.session.flush.assert_not_called()

    def test_an_attempt_already_submitted_by_another_request_is_not_graded_again(self):
        self.attempt.server_deadline_at = self.now - timedelta(seconds=1)
        def load_committed_state(attempt, *, with_for_update):
            self.assertTrue(with_for_update)
            attempt.status = AttemptStatus.submitted
            attempt.submitted_at = self.now - timedelta(seconds=2)
        self.session.refresh.side_effect = load_committed_state
        self.assertFalse(finalize_expired_attempt(self.session, self.attempt, self.now))
        self.assertEqual(self.attempt.submitted_at, self.now - timedelta(seconds=2))
        self.session.scalars.assert_not_called()
        self.session.flush.assert_not_called()

    def test_grading_failure_does_not_mark_a_submission_successful(self):
        self.attempt.server_deadline_at = self.now - timedelta(microseconds=1)
        with patch('app.services.attempts.grade_attempt', side_effect=RuntimeError('grading unavailable')):
            with self.assertRaisesRegex(RuntimeError, 'grading unavailable'):
                finalize_expired_attempt(self.session, self.attempt, self.now)
        self.assertEqual(self.attempt.status, AttemptStatus.in_progress)
        self.assertIsNone(self.attempt.submitted_at)
        self.session.flush.assert_not_called()
