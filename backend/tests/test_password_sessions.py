"""Resetting a password ends old sessions, and reset codes travel only by safe channels."""
from datetime import datetime, timedelta, timezone
import smtplib
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.v1 import auth
from app.core.config import Settings
from app.core.database import get_db
from app.core.security import create_access_token, decode_access_token, hash_password, session_is_current
from app.main import app
from app.models.entities import AuditLog, PasswordResetToken, StudentCardReference, User, UserRole
from app.services import email
from tests import test_teacher_results  # noqa: F401  Registers the SQLite column types.


class PasswordSessionTests(TestCase):
    def setUp(self):
        engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
        self.addCleanup(engine.dispose)

        def functions(connection):
            connection.create_function('gen_random_uuid', 0, lambda: uuid4().hex)
        functions(engine.raw_connection().driver_connection)
        for model in (User, StudentCardReference, PasswordResetToken, AuditLog):
            model.__table__.create(engine)
        self.db = self.enterContext(Session(engine, expire_on_commit=False))
        self.user, self.admin = [User(id=uuid4(), full_name='Synthetic', email=f'{role.value}@example.com',
            password_hash=hash_password('old-password'), role=role, is_active=True) for role in (UserRole.student, UserRole.admin)]
        self.db.add_all([self.user, self.admin])
        self.db.commit()
        self.enterContext(patch.dict(app.dependency_overrides, {get_db: lambda: self.db}))
        self.enterContext(patch.dict(auth._failed_logins, {}, clear=True))
        self.sender = self.enterContext(patch.object(auth, 'get_email_sender')).return_value
        self.client = self.enterContext(TestClient(app))

    def login(self, password='old-password'):
        response = self.client.post('/api/v1/auth/login', json={'email': self.user.email, 'password': password})
        self.client.cookies.clear()
        return response

    def me(self, token):
        return self.client.get('/api/v1/auth/me', headers={'Authorization': f'Bearer {token}'}).status_code

    def refresh(self, token):
        response = self.client.post('/api/v1/auth/refresh', headers={'Cookie': f'refresh_token={token}'})
        self.client.cookies.clear()
        return response.status_code

    def forgot(self):
        return self.client.post('/api/v1/auth/forgot-password', json={'email': self.user.email.upper()}).json()

    def reset(self, code, password='new-password'):
        return self.client.post('/api/v1/auth/reset-password', json={'token': code, 'password': password})

    def assert_old_session_ended(self, act):
        signed_in = self.login()
        access, refresh = signed_in.json()['access_token'], signed_in.cookies['refresh_token']
        self.assertEqual((self.me(access), self.refresh(refresh)), (200, 200))
        act()
        self.assertEqual((self.me(access), self.refresh(refresh)), (401, 401))
        self.assertEqual(self.login().status_code, 401)
        again = self.login('new-password')
        self.assertEqual(self.me(again.json()['access_token']), 200)
        self.assertEqual(self.refresh(again.cookies['refresh_token']), 200)

    def test_self_service_reset_ends_old_sessions_and_other_codes(self):
        with patch.object(auth, '_RESET_INTERVAL', timedelta(0)):
            first, second = self.forgot()['reset_token'], self.forgot()['reset_token']
        self.assert_old_session_ended(lambda: self.assertEqual(self.reset(second).status_code, 200))
        self.assertEqual(self.reset(second).status_code, 400)
        self.assertEqual(self.reset(first).status_code, 400)

    def test_admin_reset_ends_old_sessions(self):
        headers = {'Authorization': f'Bearer {create_access_token(str(self.admin.id), "admin")}'}
        self.assert_old_session_ended(lambda: self.assertEqual(self.client.post(
            f'/api/v1/users/{self.user.id}/reset-password', headers=headers, json={'password': 'new-password'}).status_code, 200))
        self.assertEqual(self.me(headers['Authorization'][7:]), 200)

    def test_tokens_issued_before_this_feature_still_work_until_a_reset(self):
        self.assertTrue(session_is_current({}, self.user))
        self.user.session_version = 1
        self.assertFalse(session_is_current({}, self.user))
        self.assertTrue(session_is_current(decode_access_token(create_access_token('x', None, 1)), self.user))

    def test_code_is_returned_only_on_a_local_environment_but_always_emailed(self):
        for environment, visible in (('development', True), ('test', True), ('production', False),
                                     ('staging', False), ('Prodution', False), ('', False)):
            with self.subTest(environment=environment), patch.object(auth.settings, 'ENVIRONMENT', environment), \
                    patch.object(auth, '_RESET_INTERVAL', timedelta(0)):
                self.sender.reset_mock()
                self.assertEqual('reset_token' in self.forgot(), visible)
                recipient, _, body = self.sender.send.call_args.args
                self.assertEqual(recipient, self.user.email)
                self.assertRegex(body, r'[\w-]{40,}')

    def test_repeated_requests_send_one_code_a_minute(self):
        self.forgot(); self.forgot()
        self.assertEqual(self.sender.send.call_count, 1)
        row = self.db.scalar(select(PasswordResetToken))
        row.created_at = datetime.now(timezone.utc) - timedelta(minutes=2)
        self.db.commit()
        self.forgot()
        self.assertEqual(self.sender.send.call_count, 2)


class SmtpTests(TestCase):
    def test_smtp_needs_a_server_and_sender_and_hides_the_password(self):
        with self.assertRaises(ValidationError):
            Settings(_env_file=None, EMAIL_PROVIDER='smtp')
        config = Settings(_env_file=None, EMAIL_PROVIDER='smtp', SMTP_HOST='mail.test', SMTP_FROM='a@b.test', SMTP_PASSWORD='private-value')
        self.assertNotIn('private-value', repr(config))

    def test_message_is_sent_over_starttls_and_a_failure_is_not_raised(self):
        values = dict(EMAIL_PROVIDER='smtp', SMTP_HOST='mail.test', SMTP_FROM='owl@b.test', SMTP_USERNAME='u', SMTP_PASSWORD='p')
        server = MagicMock()
        server.__enter__.return_value = server
        with patch.multiple(email.settings, **values), patch.object(email.smtplib, 'SMTP', return_value=server), \
                patch.object(email._outbox, 'submit', lambda function, *args: function(*args)):
            email.get_email_sender().send('to@b.test', 'Hai\r\ndòng', 'Nội dung')
            self.assertEqual([call[0] for call in server.method_calls], ['starttls', 'login', 'send_message'])
            sent = server.send_message.call_args.args[0]
            self.assertEqual((sent['To'], sent['Subject'], sent.get_content().strip()), ('to@b.test', 'Hai dòng', 'Nội dung'))
            server.login.side_effect = smtplib.SMTPAuthenticationError(535, b'no')
            with self.assertLogs('app.email', 'ERROR') as logs:
                email.get_email_sender().send('to@b.test', 'x', 'y')
            self.assertNotIn('to@b.test', str(logs.output))
