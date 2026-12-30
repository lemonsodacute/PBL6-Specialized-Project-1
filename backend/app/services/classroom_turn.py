"""Issue temporary ICE credentials to admitted classroom participants only."""
import asyncio
import logging
import os
import re
from pathlib import Path

import aiohttp
from dotenv import dotenv_values

logger = logging.getLogger(__name__)
_KEYFILE = Path(__file__).resolve().parents[2] / 'private' / 'cloudflare-turn.env'
# Allow only Cloudflare's browser-compatible endpoints. Do not forward the
# provider response wholesale or expose the long-lived TURN key to the SDK.
_ALLOWED = frozenset({
    'stun:stun.cloudflare.com:3478',
    'turn:turn.cloudflare.com:3478?transport=udp',
    'turn:turn.cloudflare.com:3478?transport=tcp',
    'turn:turn.cloudflare.com:80?transport=tcp',
    'turns:turn.cloudflare.com:5349?transport=tcp',
    'turns:turn.cloudflare.com:443?transport=tcp',
})


def _credentials():
    values = dotenv_values(_KEYFILE, encoding='utf-8-sig', interpolate=False) if _KEYFILE.is_file() else {}
    return tuple((os.environ.get(k) or values.get(k) or '').strip() for k in ('TURN_KEY_ID', 'TURN_KEY_API_TOKEN'))


def _servers(data, secret: str) -> list[dict]:
    entries = data.get('iceServers') if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    result = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        urls = entry.get('urls')
        if isinstance(urls, str):
            urls = [urls]
        if not isinstance(urls, list):
            continue
        allowed = [url for url in urls if isinstance(url, str) and url in _ALLOWED]
        relay = [url for url in allowed if url.startswith(('turn:', 'turns:'))]
        stun = [url for url in allowed if url.startswith('stun:')]
        if stun:
            result.append({'urls': stun})
        username, credential = entry.get('username'), entry.get('credential')
        if relay and all(isinstance(value, str) and value and secret not in value for value in (username, credential)):
            result.append({'urls': relay, 'username': username, 'credential': credential})
    return result if any('credential' in row for row in result) else []


async def classroom_ice_servers() -> list[dict]:
    """Leave LiveKit defaults intact if TURN is disabled, unavailable or misconfigured."""
    try:
        uid, secret = _credentials()
        if not uid and not secret:
            return []
        if not re.fullmatch(r'[a-zA-Z0-9_-]{16,80}', uid) or not secret or not secret.isascii() or any(c.isspace() for c in secret):
            logger.warning('Invalid classroom TURN configuration')
            return []
        endpoint = f'https://rtc.live.cloudflare.com/v1/turn/keys/{uid}/credentials/generate-ice-servers'
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as client:
            async with client.post(endpoint, headers={'Authorization': f'Bearer {secret}'},
                                   json={'ttl': 14400}, allow_redirects=False) as response:
                if response.status in (200, 201):
                    servers = _servers(await response.json(), secret)
                    if servers:
                        return servers
                logger.warning('Classroom TURN unavailable (HTTP %s)', response.status)
    except (OSError, asyncio.TimeoutError, ValueError, aiohttp.ClientError):
        logger.warning('Classroom TURN temporarily unavailable')
    return []
