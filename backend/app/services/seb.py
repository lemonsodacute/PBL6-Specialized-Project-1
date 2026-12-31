"""Per-exam Safe Exam Browser settings and SEB Config Key validation."""
import base64
import hashlib
import hmac
import json
import plistlib
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

from app.core.config import settings


def required(exam):
    extra = exam.extra_settings_json
    return isinstance(extra, dict) and extra.get('require_seb') is True


def apply_setting(values, exam=None):
    enabled = values.pop('require_seb', None)
    if enabled is None and 'extra_settings_json' not in values:
        return
    previous = exam.extra_settings_json if exam else None
    extra = values.get('extra_settings_json', previous)
    if extra is not None and not isinstance(extra, dict):
        if enabled or (exam and required(exam)):
            raise HTTPException(422, 'Invalid SEB settings')
        return
    merged = dict(extra or {})
    merged.pop('require_seb', None)
    if enabled is None:
        enabled = exam is not None and required(exam)
    if enabled:
        merged['require_seb'] = True
    if merged or isinstance(extra, dict):
        values['extra_settings_json'] = merged


def web_origin():
    origin = settings.SEB_WEB_ORIGIN.rstrip('/')
    url = urlsplit(origin)
    if (url.scheme != 'https' and not (url.scheme == 'http' and url.hostname in ('localhost','127.0.0.1'))) or not url.hostname or url.path or url.query or url.fragment or url.username:
        raise HTTPException(503, 'Invalid SEB_WEB_ORIGIN')
    return origin


def profile(exam):
    origin = web_origin()
    return {
        'startURL': f'{origin}/login?sebExam={exam.id}',
        'sebConfigPurpose': 0,
        'sendBrowserExamKey': True,
        'allowQuit': True,
        'allowDeveloperConsole': False,
        'browserWindowAllowAddressBar': False,
        'clipboardPolicy': 1,
        'createNewDesktop': True,
        'killExplorerShell': False,
        'URLFilterEnable': True,
        'URLFilterEnableContentFilter': False,
        # SEB blocks unmatched URLs by default. An explicit wildcard block
        # overrides the allow rule, including the exam login page.
        'URLFilterRules': [
            {'active': True, 'action': 1, 'expression': origin + '/*', 'regex': False},
        ],
        'browserMediaCaptureCamera': exam.require_camera,
        'browserMediaCaptureMicrophone': exam.require_mic,
    }


def download(exam):
    return base64.b64encode(plistlib.dumps(profile(exam))).decode('ascii')


def _ordered(value):
    if isinstance(value, dict):
        return {k: _ordered(value[k]) for k in sorted(value, key=str.casefold)}
    if isinstance(value, list):
        return [_ordered(item) for item in value]
    return value


def verified(request: Request, exam) -> bool:
    # SEB calculates a distinct header for each absolute URL, including the query.
    if request is None:
        return False
    header = request.headers.get('X-SafeExamBrowser-ConfigKeyHash', '')
    if len(header) != 64 or not header.isascii():
        return False
    serialized = json.dumps(_ordered(profile(exam)), separators=(',', ':'), ensure_ascii=False)
    config_key = hashlib.sha256(serialized.encode()).hexdigest()
    expected = hashlib.sha256((str(request.url) + config_key).encode()).hexdigest()
    return hmac.compare_digest(header, expected)


def enforce(request: Request, exam):
    if required(exam) and not verified(request, exam):
        raise HTTPException(403, detail={'code': 'SEB_REQUIRED',
            'message': 'Hãy mở đề bằng Safe Exam Browser với cấu hình của đề này.',
            'details': {'exam_id': str(exam.id)}})
