import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from aiohttp import web
from aiohttp.test_utils import TestServer
from fastapi import HTTPException

from app.services import recording_provider as provider
from app.services.recording_storage import LocalRecordingStorage


class RecordingAdapterTests(IsolatedAsyncioTestCase):
    async def test_health_requires_200_and_does_not_follow_redirect(self):
        async def health(request):
            if request.match_info['status']=='302':
                raise web.HTTPFound('/200')
            return web.Response(status=int(request.match_info['status']))

        app=web.Application()
        app.router.add_get('/{status}',health)
        async with TestServer(app) as server:
            settings=SimpleNamespace(CLASS_RECORDING_ENABLED=True,LIVEKIT_EGRESS_HEALTH_URL='')
            with patch.object(provider,'get_settings',return_value=settings):
                adapter=provider.LiveKitRecordingProvider()
                self.assertFalse(await adapter.available())
                for code,expected in [(200,True),(204,False),(302,False),(503,False)]:
                    with self.subTest(code=code):
                        settings.LIVEKIT_EGRESS_HEALTH_URL=str(server.make_url(f'/{code}'))
                        self.assertEqual(await adapter.available(),expected)
                settings.CLASS_RECORDING_ENABLED=False
                settings.LIVEKIT_EGRESS_HEALTH_URL=str(server.make_url('/200'))
                self.assertFalse(await adapter.available())

    async def test_egress_requests_preserve_room_output_and_provider_id(self):
        adapter=provider.LiveKitRecordingProvider()
        transport=AsyncMock()
        settings=SimpleNamespace(LIVEKIT_EGRESS_OUTPUT_ROOT='/qa-output',RECORDING_FRAMERATE=15)
        with patch.object(adapter,'_call',transport),patch.object(provider,'get_settings',return_value=settings):
            transport.return_value=SimpleNamespace(egress_id='qa-egress')
            receipt=await adapter.start('qa-room','qa.mp4')
            self.assertEqual(receipt.egress_id,'qa-egress')
            method,request=transport.await_args.args
            self.assertEqual(method,'start_egress')
            self.assertEqual(request.room_name,'qa-room')
            self.assertEqual(request.outputs[0].file.filepath,'/qa-output/qa.mp4')
            self.assertEqual(request.advanced.framerate,15)
            await adapter.stop(receipt.egress_id)
            method,request=transport.await_args.args
            self.assertEqual((method,request.egress_id),('stop_egress','qa-egress'))
            transport.return_value=SimpleNamespace(items=['current','previous'])
            self.assertEqual(await adapter.list('qa-room'),['current','previous'])
            method,request=transport.await_args.args
            self.assertEqual((method,request.room_name),('list_egress','qa-room'))

    async def test_timeout_is_mapped_to_retryable_http_status(self):
        fixture=SimpleNamespace(LIVEKIT_API_URL='http://127.0.0.1',LIVEKIT_URL='ws://127.0.0.1',
            LIVEKIT_API_KEY='qa',LIVEKIT_API_SECRET='qa',ENVIRONMENT='test')
        with patch('app.services.classroom_provider.get_settings',return_value=fixture),patch.object(provider.api,'LiveKitAPI') as client:
            client.return_value.__aenter__.side_effect=TimeoutError('QA provider timeout')
            with self.assertRaises(HTTPException) as caught:
                await provider.LiveKitRecordingProvider().stop('qa-egress')
            self.assertEqual(caught.exception.status_code,503)
            self.assertEqual(caught.exception.detail['code'],'RECORDING_PROVIDER_UNAVAILABLE')


class RecordingRetentionTests(TestCase):
    def test_cleanup_candidates_obey_name_and_exact_age_boundary(self):
        with TemporaryDirectory() as directory:
            storage=LocalRecordingStorage(Path(directory))
            older,exact,newer=(f'{uuid4()}.mp4' for _ in range(3))
            for name,stamp in [(older,999),(exact,1000),(newer,1001),('meeting.mp4',999)]:
                path=Path(directory)/name
                path.write_bytes(b'QA')
                os.utime(path,(stamp,stamp))
            self.assertEqual(storage.old_keys(1000),[older])
            storage.delete(older)
            storage.delete(older)
            self.assertTrue(storage.path(exact).exists())
            self.assertFalse(storage.old_keys(1000))
