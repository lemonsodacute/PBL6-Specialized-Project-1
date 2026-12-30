from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

from sqlalchemy import select

from app.core import security
from app.models.entities import Answer
from tests import test_proctor_lock


class SessionRenewalTests(TestCase):
    def setUp(self):
        fixture = test_proctor_lock.ProctorLockTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.db, self.client, self.data = fixture.db, fixture.h.client, fixture.f
        self.enterContext(patch.object(security.settings, 'ACCESS_TOKEN_EXPIRE_MINUTES', 60))
        self.enterContext(patch.object(security.settings, 'REFRESH_TOKEN_EXPIRE_DAYS', 14))
        self.uid = str(self.data.active.id)
        self.scope = {'user_id': self.uid, 'session_version': 0}
        self.base = f'/api/v1/attempts/{self.data.progress.id}'
        self.refresh_path = '/api/v1/auth/refresh'

    def credentials(self, age):
        with patch('app.core.security.datetime') as clock:
            clock.now.return_value = datetime.now(timezone.utc) - timedelta(minutes=age)
            token = security.create_access_token(self.uid, 'student')
            cookie = security.create_refresh_token(self.uid)
        self.client.cookies.clear()
        self.client.cookies.set('refresh_token', cookie)
        return {'Authorization': f'Bearer {token}'}

    def save(self, headers, choice):
        return self.client.put(self.base + '/answers', headers=headers, json={
            'question_id': str(self.data.questions[0].id), 'answer_content': {'selected_option_id': choice}
        })

    def test_exam_before_and_after_hour(self):
        for age in (16, 30, 59):
            with self.subTest(minutes=age):
                self.assertEqual(self.save(self.credentials(age), 'a').status_code, 200)
        stale = self.credentials(61)
        self.assertEqual(self.save(stale, 'b').status_code, 401)
        self.assertEqual(self.client.post(self.refresh_path, headers=stale, json=self.scope).status_code, 401)
        result = self.client.post(self.refresh_path, json=self.scope)
        self.assertEqual(result.status_code, 200)
        self.assertIn('Max-Age=3600', result.headers['set-cookie'])
        self.assertNotIn('refresh_token=', result.headers['set-cookie'])
        self.assertEqual(result.json()['user']['id'], self.uid)
        fresh = {'Authorization': 'Bearer ' + result.json()['access_token']}
        self.assertEqual(self.save(fresh, 'b').status_code, 200)
        answer = self.db.scalar(select(Answer).where(Answer.attempt_id == self.data.progress.id,
                                                    Answer.question_id == self.data.questions[0].id))
        self.assertEqual(answer.answer_content, {'selected_option_id': 'b'})
        submitted = self.client.post(self.base + '/submit', headers=fresh)
        self.assertEqual(submitted.status_code, 200)
        self.assertEqual(submitted.json()['data']['status'], 'submitted')

    def test_tab_cannot_change_accounts_on_renewal(self):
        self.credentials(61)
        self.client.cookies.set('refresh_token', security.create_refresh_token(str(self.data.other.id)))
        response = self.client.post(self.refresh_path, json=self.scope)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()['error']['code'], 'SESSION_ACCOUNT_MISMATCH')
        self.assertNotIn('set-cookie', response.headers)

    def test_renewal_requires_a_current_cookie_and_account(self):
        self.client.cookies.clear()
        self.assertEqual(self.client.post(self.refresh_path, json=self.scope).status_code, 401)
        self.credentials(15 * 24 * 60)
        self.assertEqual(self.client.post(self.refresh_path, json=self.scope).status_code, 401)
        self.credentials(61)
        self.data.active.is_active = False
        self.db.commit()
        self.assertEqual(self.client.post(self.refresh_path, json=self.scope).status_code, 401)
        self.data.active.is_active = True
        self.data.active.session_version = 1
        self.db.commit()
        self.assertEqual(self.client.post(self.refresh_path, json=self.scope).status_code, 401)
        self.client.cookies.set('refresh_token', security.create_refresh_token(self.uid, 1))
        self.assertEqual(self.client.post(self.refresh_path, json=self.scope).status_code, 401)


    def test_active_exam_renews_across_eight_hours_without_extending_the_exam_deadline(self):
        start = datetime.now(timezone.utc)
        deadline = start + timedelta(hours=13)
        self.data.exam.duration_minutes = 13 * 60
        self.data.progress.server_deadline_at = deadline
        self.db.commit()
        headers = self.credentials(0)
        renewals = 0
        for minute in sorted({0, 16, 30, 59, 60, 61, 90, 480, 481, 719, 720, *range(55, 721, 55)}):
            class Clock(datetime):
                @classmethod
                def now(cls, tz=None):
                    return cls.fromtimestamp((start + timedelta(minutes=minute)).timestamp(), tz)
            with self.subTest(minute=minute), patch('jose.jwt.datetime', Clock), \
                    patch('app.core.security.datetime', Clock), patch('app.api.v1.attempts.datetime', Clock):
                if minute and minute % 55 == 0:
                    result = self.client.post(self.refresh_path, json=self.scope)
                    self.assertEqual(result.status_code, 200)
                    self.assertNotIn('refresh_token=', result.headers['set-cookie'])
                    self.assertEqual(result.json()['user']['id'], self.uid)
                    headers = {'Authorization': 'Bearer ' + result.json()['access_token']}
                    renewals += 1
                answer = 'a' if minute % 2 == 0 else 'b'
                self.assertEqual(self.save(headers, answer).status_code, 200)
                stored = self.db.scalar(select(Answer).where(Answer.attempt_id == self.data.progress.id,
                                                             Answer.question_id == self.data.questions[0].id))
                self.assertEqual(stored.answer_content, {'selected_option_id': answer})
                if minute == 720:
                    result = self.client.post(self.base + '/submit', headers=headers)
                    self.assertEqual(result.status_code, 200)
                    self.assertEqual(result.json()['data']['status'], 'submitted')
        self.assertEqual(renewals, 13)
        self.assertEqual(self.data.progress.server_deadline_at.replace(tzinfo=timezone.utc), deadline)

    def test_refresh_cookie_has_absolute_time_limit(self):
        self.credentials(14 * 24 * 60 - 1)
        renewed = self.client.post(self.refresh_path, json=self.scope)
        self.assertEqual(renewed.status_code, 200)
        self.assertNotIn('refresh_token=', renewed.headers['set-cookie'])
        self.credentials(14 * 24 * 60 + 1)
        expired = self.client.post(self.refresh_path, json=self.scope)
        self.assertEqual(expired.status_code, 401)
        self.assertNotIn('set-cookie', expired.headers)
