import asyncio
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

from app.services import classroom_turn as turn

TURN = 'turns:turn.cloudflare.com:443?transport=tcp'
STUN = 'stun:stun.cloudflare.com:3478'
CONFIG = ('a' * 32, 'sensitive-test-value')


class TurnTests(IsolatedAsyncioTestCase):
    async def test_incomplete_setup_does_not_send_a_request(self):
        with patch.object(turn.aiohttp, 'ClientSession') as client:
            for pair in [('', ''), ('x/bad', 'secret'), ('a' * 32, '')]:
                with patch.object(turn, '_credentials', return_value=pair):
                    self.assertEqual(await turn.classroom_ice_servers(), [])
            client.assert_not_called()

    def test_reject_partial_or_untrusted_data(self):
        for value in [None, [], {}, {'iceServers': 'broken'}, {'iceServers': [
            {'urls': 'turn:invalid.test', 'credential': 'dummy', 'username': 'fake'},
            {'urls': TURN, 'username': 'missing-secret'},
            {'urls': TURN, 'username': 'wrong-secret', 'credential': CONFIG[1]},
            {'urls': STUN}]}]:
            self.assertEqual(turn._servers(value, CONFIG[1]), [])

    async def test_cloudflare_response_and_fallback(self):
        with patch.object(turn, '_credentials', return_value=CONFIG), patch.object(turn.aiohttp, 'ClientSession') as factory:
            client = factory.return_value.__aenter__.return_value
            client.post = MagicMock()
            reply = client.post.return_value.__aenter__.return_value
            reply.json = AsyncMock(return_value={'iceServers': [
                {'urls': [STUN, 'stun:stun.cloudflare.com:443']},
                {'urls': [TURN, 'turn:turn.cloudflare.com:443?transport=udp', 'turn:invalid.test'],
                 'username': 'temp', 'credential': 'temp-password', 'debug': CONFIG[1]}]})
            for status in (200, 201):
                reply.status = status
                result = await turn.classroom_ice_servers()
                self.assertEqual(result, [{'urls': [STUN]}, {'urls': [TURN], 'username': 'temp', 'credential': 'temp-password'}])
                self.assertFalse(client.post.call_args.kwargs['allow_redirects'])
                self.assertEqual(client.post.call_args.kwargs['json'], {'ttl': 14400})
            with self.assertLogs(turn.logger, level='WARNING') as out:
                for status in (302, 403, 429, 500):
                    reply.status = status
                    self.assertEqual(await turn.classroom_ice_servers(), [])
                client.post.side_effect = asyncio.TimeoutError(CONFIG[1])
                self.assertEqual(await turn.classroom_ice_servers(), [])
            self.assertNotIn(CONFIG[1], str(out.output))
