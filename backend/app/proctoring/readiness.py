"""Check the local verifier independently of a student's frame submissions."""
import asyncio
import logging
import time

import httpx

from app.core.config import settings
from proctor_worker.protocol import KEY_FILE, URL

logger = logging.getLogger(__name__)
_last_probe = None


def idle_status(provider):
    if not settings.PROCTOR_CLIENT_SCREENING or not _last_probe:
        return 'UNAVAILABLE'
    stamp, ready = _last_probe
    if time.monotonic() - stamp >= settings.PROCTOR_MODEL_HEALTH_TIMEOUT_SECONDS:
        return 'UNAVAILABLE'
    return 'ACTIVE' if provider in ready else 'UNAVAILABLE'


async def probe():
    global _last_probe
    ready = set()
    try:
        key = (await asyncio.to_thread(KEY_FILE.read_text, encoding='ascii')).strip()
        if len(key) < 32:
            raise ValueError('Missing worker credential')
        async with httpx.AsyncClient(base_url=URL, trust_env=False, follow_redirects=False, timeout=2) as client:
            response = await client.get('/health', headers={'X-Proctor-Worker-Key': key})
            response.raise_for_status()
            data = response.json()
            if isinstance(data, dict):
                if data.get('model_loaded') is True and data.get('yolo') == 'READY':
                    ready.add('local_yolo')
                if data.get('gaze') in ('READY', 'UNCALIBRATED'):
                    ready.add('local_gaze')
    except (OSError, ValueError, httpx.HTTPError):
        logger.debug('Local proctor verifier is unavailable')
    _last_probe = (time.monotonic(), ready)


async def monitor():
    global _last_probe
    try:
        while True:
            await probe()
            await asyncio.sleep(min(20, settings.PROCTOR_MODEL_HEALTH_TIMEOUT_SECONDS / 2))
    finally:
        _last_probe = None
