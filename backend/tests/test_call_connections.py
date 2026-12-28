"""Camera signaling must not reserve database connections while students are online."""
import asyncio
import threading
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import QueuePool
from starlette.websockets import WebSocketDisconnect

from app.api.v1 import calls
from app.models.entities import AttemptStatus, Exam, ExamAttempt, User, UserRole


class CameraConnectionTests(IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.engine = create_engine(f'sqlite:///{directory}/calls.db', poolclass=QueuePool,
                                   pool_size=1, max_overflow=0, pool_timeout=1,
                                   connect_args={'check_same_thread': False})
        self.addCleanup(self.engine.dispose)
        self.teacher = SimpleNamespace(id=uuid4(), role=UserRole.teacher, is_active=True, session_version=0)
        self.student = SimpleNamespace(id=uuid4(), role=UserRole.student, is_active=True, session_version=0)
        self.other = SimpleNamespace(id=uuid4(), role=UserRole.teacher, is_active=True, session_version=0)
        self.exam = SimpleNamespace(id=uuid4(), created_by=self.teacher.id)
        self.attempts = {}
        self.auth_threads = set()
        records = self

        class LookupSession(Session):
            def get(self, model, key, **kwargs):
                # Real checkout/transaction, with synthetic records so no production DB is used.
                records.auth_threads.add(threading.get_ident())
                self.execute(text('SELECT 1'))
                if model is User:
                    return next((user for user in (records.teacher, records.student, records.other) if user.id == key), None)
                if model is ExamAttempt:
                    return records.attempts.get(key)
                if model is Exam:
                    return records.exam if key == records.exam.id else None

        self.enterContext(patch.object(calls, 'SessionLocal', lambda: LookupSession(bind=self.engine)))
        self.enterContext(patch.object(calls, 'decode_access_token', lambda token: {'sub': str(UUID(token))}))
        self.enterContext(patch.object(calls, 'call_rooms', calls.CallRoomManager()))

    def attempt(self):
        row = SimpleNamespace(id=uuid4(), exam_id=self.exam.id, student_id=self.student.id, status=AttemptStatus.in_progress)
        self.attempts[row.id] = row
        return row

    def socket(self, actor=None, hold=False):
        engine = self.engine

        class Socket:
            headers = {'authorization': f'Bearer {(actor or self.teacher).id}'}

            def __init__(self):
                self.accepted = asyncio.Event()
                self.release = asyncio.Event()
                self.closed = None
                self.connections_at_accept = None
                self.sent = []

            async def accept(self):
                self.connections_at_accept = engine.pool.checkedout()
                self.accepted.set()

            async def close(self, code=1000, reason=None):
                self.closed = code

            async def receive_json(self):
                if hold:
                    await self.release.wait()
                raise WebSocketDisconnect()

            async def send_json(self, message):
                self.sent.append(message)

        return Socket()

    async def test_authorization_returns_connection_before_accept_and_runs_off_event_loop(self):
        socket = self.socket()
        await calls.relay_call(socket, self.attempt().id, 'teacher')
        self.assertEqual(socket.connections_at_accept, 0, 'A live camera must not pin a DB connection')
        self.assertNotIn(threading.get_ident(), self.auth_threads, 'DB waits must not block all WebSockets/HTTP')
        self.assertEqual(self.engine.pool.checkedout(), 0)

    async def test_thirty_live_cameras_work_with_one_database_connection(self):
        sockets = [self.socket(hold=True) for _ in range(30)]
        tasks = [asyncio.create_task(calls.relay_call(socket, self.attempt().id, 'teacher')) for socket in sockets]
        try:
            await asyncio.wait_for(asyncio.gather(*(socket.accepted.wait() for socket in sockets)), 5)
            self.assertEqual(self.engine.pool.checkedout(), 0)
            with self.engine.connect() as connection:
                self.assertEqual(connection.scalar(text('SELECT 42')), 42)
            self.assertEqual(len(calls.call_rooms.rooms), 30)
        finally:
            for socket in sockets:
                socket.release.set()
            await asyncio.gather(*tasks)
        self.assertEqual(dict(calls.call_rooms.rooms), {})

    async def test_permission_and_room_exclusivity_are_preserved(self):
        attempt = self.attempt()
        denied = self.socket(self.other)
        await calls.relay_call(denied, attempt.id, 'teacher')
        self.assertEqual(denied.closed, 1008)
        self.assertFalse(denied.accepted.is_set())
        first = self.socket(hold=True)
        task = asyncio.create_task(calls.relay_call(first, attempt.id, 'teacher'))
        try:
            await asyncio.wait_for(first.accepted.wait(), 2)
            duplicate = self.socket()
            await calls.relay_call(duplicate, attempt.id, 'teacher')
            self.assertEqual(duplicate.closed, 1008)
            student = self.socket(self.student)
            await calls.relay_call(student, attempt.id, 'student')
            self.assertTrue(student.accepted.is_set())
            self.assertEqual(first.sent[-1], {'type': 'call-end', 'reason': 'disconnected'})
        finally:
            first.release.set()
            await task
        self.assertEqual(self.engine.pool.checkedout(), 0)
