from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException, Request

from app.services import seb


class SebTest(TestCase):
    def setUp(self):
        origin = patch.object(seb.settings, 'SEB_WEB_ORIGIN', 'http://localhost:3000')
        origin.start()
        self.addCleanup(origin.stop)
        self.exam = SimpleNamespace(id='aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
            require_camera=True, require_mic=True, extra_settings_json={'require_seb': True})

    def test_filter_allows_exam_origin_without_overriding_block(self):
        profile = seb.profile(self.exam)
        self.assertTrue(profile['URLFilterEnable'])
        self.assertEqual(profile['URLFilterRules'], [
            dict(active=True, action=1, expression='http://localhost:3000/*', regex=False)])
        self.assertEqual(profile['startURL'], f'http://localhost:3000/login?sebExam={self.exam.id}')

    def test_windows_config_key(self):
        # Synthetic localhost profile with only the exam origin allowed.
        value = b'3d3c02f2b909c85afd6d7f91d83c41605075dcd2ccff3f50570505ee786a40c3'
        scope = dict(type='http', scheme='http', server=('localhost', 8000),
                     path='/api/v1/attempts/start', query_string=b'',
                     headers=[(b'x-safeexambrowser-configkeyhash', value)])
        seb.enforce(Request(scope), self.exam)
        for change in [dict(headers=[]), dict(path='/api/v1/attempts/other')]:
            with self.assertRaises(HTTPException) as error:
                seb.enforce(Request({**scope, **change}), self.exam)
            self.assertEqual(error.exception.status_code, 403)
        self.exam.id = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb'
        self.assertFalse(seb.verified(Request(scope), self.exam))

    def test_toggle_preserves_other_settings(self):
        self.exam.extra_settings_json['show_answers'] = False
        values = {'require_seb': False}
        seb.apply_setting(values, self.exam)
        self.assertEqual(values, {'extra_settings_json': {'show_answers': False}})
        self.exam.extra_settings_json = values['extra_settings_json']
        seb.enforce(None, self.exam)
        values = {'require_seb': True}
        seb.apply_setting(values, self.exam)
        self.assertEqual(values['extra_settings_json'], {'show_answers': False, 'require_seb': True})

    def test_ordinary_exam_does_not_gain_settings(self):
        values = {'require_seb': False}
        seb.apply_setting(values)
        self.assertEqual(values, {})
