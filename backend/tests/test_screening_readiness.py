from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
import time
import httpx

from app.proctoring import readiness


class ScreeningReadinessTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(readiness.settings, 'PROCTOR_CLIENT_SCREENING', True))
        self.enterContext(patch.object(readiness, '_last_probe', None))

    async def test_only_authenticated_worker_counts_when_no_image_is_sent(self):
        client = httpx.AsyncClient
        def reply(request):
            self.assertEqual(request.url.path, '/health')
            self.assertEqual(request.headers['X-Proctor-Worker-Key'], 'x'*36)
            self.assertEqual(request.content, b'')
            return httpx.Response(200, json={'yolo':'READY','model_loaded':True,'gaze':'UNAVAILABLE'})
        with patch.object(readiness.asyncio,'to_thread',AsyncMock(return_value='x'*36)), \
                patch.object(readiness.httpx,'AsyncClient',lambda **kw:client(transport=httpx.MockTransport(reply),**kw)):
            await readiness.probe()
        self.assertEqual(readiness.idle_status('local_yolo'),'ACTIVE')
        self.assertEqual(readiness.idle_status('local_gaze'),'UNAVAILABLE')
        self.assertEqual(readiness.idle_status('third_party'),'UNAVAILABLE')
        with patch.object(readiness.asyncio,'to_thread',AsyncMock(side_effect=OSError())):
            await readiness.probe()
        self.assertEqual(readiness.idle_status('local_yolo'),'UNAVAILABLE')

    async def test_expiry_and_opt_out(self):
        readiness._last_probe = time.monotonic()-3601, {'local_yolo'}
        self.assertEqual(readiness.idle_status('local_yolo'),'UNAVAILABLE')
        readiness._last_probe = time.monotonic(), {'local_yolo'}
        with patch.object(readiness.settings,'PROCTOR_CLIENT_SCREENING',False):
            self.assertEqual(readiness.idle_status('local_yolo'),'UNAVAILABLE')
