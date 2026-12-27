"""Exercise the worker HTTP route with blocked native inference, no webcam."""
import asyncio
from io import BytesIO
from threading import Event
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
import httpx
from PIL import Image
from proctor_worker import main as worker
from proctor_worker.protocol import Gaze, Objects


class WorkerIsolationTests(IsolatedAsyncioTestCase):
    async def test_simultaneous_candidates_queue_then_release_or_time_out(self):
        from fastapi import HTTPException
        lock = asyncio.Lock()
        with patch.object(worker.app.state,'object_lock',lock,create=True):
            await lock.acquire()
            waiting = asyncio.create_task(worker.acquire_slot('object_lock', .5))
            await asyncio.sleep(0)
            self.assertFalse(waiting.done())
            lock.release()
            self.assertIs(await waiting, lock)
            with self.assertRaises(HTTPException) as busy:
                await worker.acquire_slot('object_lock', .01)
            self.assertEqual(busy.exception.status_code,429)
            self.assertTrue(lock.locked())
            lock.release()

    async def test_gaze_timeout_never_blocks_yolo_or_reuses_delayed_result(self):
        await self.assert_isolation('gaze')

    async def test_combined_request_releases_yolo_before_waiting_for_gaze(self):
        await self.assert_isolation('both')

    async def assert_isolation(self, module):
        release, entered = Event(), Event()
        calls = []
        def blocked(_tracker, _data):
            calls.append(1)
            entered.set()
            release.wait(2)
            return Gaze(status='OK', face_detected=False, raw_status='KHONG_THAY_MAT')
        class Yolo:
            async def detect(self, data):
                return Objects(status='OK')
        for name, value in dict(busy=False, object_busy=False, gaze_task=None,
                                gaze=object(), yolo=Yolo(), key='synthetic-key').items():
            self.enterContext(patch.object(worker.app.state, name, value, create=True))
        self.enterContext(patch.object(worker, 'gaze_infer', blocked))
        self.enterContext(patch.object(worker, 'GAZE_TIMEOUT_SECONDS', .03, create=True))
        buffer = BytesIO()
        Image.new('RGB', (8, 8)).save(buffer, format='JPEG')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=worker.app),
                base_url='http://worker', headers={'X-Proctor-Worker-Key':'synthetic-key',
                                                  'Content-Type':'image/jpeg'}) as client:
            task = asyncio.create_task(client.post('/infer?module='+module, content=buffer.getvalue()))
            try:
                for _ in range(50):
                    if entered.is_set(): break
                    await asyncio.sleep(.005)
                self.assertTrue(entered.is_set())
                await asyncio.sleep(.05)
                objects = await client.post('/infer?module=object_detection', content=buffer.getvalue())
                self.assertEqual(objects.status_code, 200)
                self.assertEqual(objects.json()['object_detection']['status'], 'OK')
                response = await asyncio.wait_for(task, .3)
                self.assertEqual(response.json()['gaze']['status'], 'UNAVAILABLE')
                again = await client.post('/infer?module=gaze', content=buffer.getvalue())
                self.assertEqual(again.json()['gaze']['status'], 'UNAVAILABLE')
                self.assertEqual(len(calls), 1)  # Never queue another thread for a hung tracker.
            finally:
                release.set()
                await task
                pending = getattr(worker.app.state, 'gaze_task', None)
                if pending:
                    await pending
            # Restore a realistic deadline for the new task; 30ms is used only
            # to force the blocked-call timeout and is flaky under build load.
            with patch.object(worker, 'GAZE_TIMEOUT_SECONDS', 1.5):
                fresh = await client.post('/infer?module=gaze', content=buffer.getvalue())
            self.assertEqual(fresh.json()['gaze']['status'], 'OK')
            self.assertEqual(len(calls), 2)


class BackendGazeBudgetTests(IsolatedAsyncioTestCase):
    async def test_slow_gaze_cannot_hold_each_browser_frame_for_full_model_timeout(self):
        from datetime import datetime, timedelta, timezone
        from uuid import uuid4
        from app.core.config import settings
        from app.proctoring.adapters import AdapterRuntime, AdapterContext, MonitoringFrame, RawPrediction, factories
        from app.proctoring.local_policy import local_models
        class ObjectsAdapter:
            async def start(self, context): pass
            async def stop(self): pass
            async def process_frame(self, frame):
                return [RawPrediction(label=label, confidence=.81, occurred_at=frame.occurred_at)
                        for label in ('cell phone','book')]
        class StalledGaze(ObjectsAdapter):
            async def process_frame(self, frame):
                await asyncio.Event().wait()
        self.enterContext(patch.object(settings, 'PROCTOR_MODEL_ENABLED', True))
        self.enterContext(patch.object(settings, 'PROCTOR_MODEL_TIMEOUT', 5.))
        self.enterContext(patch.object(settings, 'PROCTOR_MODELS', local_models()))
        self.enterContext(patch.dict(factories, {'local_yolo': lambda _: ObjectsAdapter(),
                                               'local_gaze': lambda _: StalledGaze()}))
        runtime=AdapterRuntime(); context=AdapterContext(uuid4(),uuid4(),uuid4())
        now=datetime.now(timezone.utc); events=[]
        try:
            for index in range(3):
                frame=MonitoringFrame(b'synthetic-frame','image/jpeg',now+timedelta(milliseconds=500*index))
                # Real wait_for cancellation; the old 5-second gaze path fails here.
                output,health=await asyncio.wait_for(runtime.process_frame(context,frame),1.5)
                events.extend(output)
                self.assertIn(('local_yolo','ACTIVE',None),health)
                self.assertIn(('local_gaze','DEGRADED','MODEL_TIMEOUT'),health)
            self.assertEqual({event.event_type for event in events},{'object_phone','object_book'})
        finally:
            await runtime.close()
