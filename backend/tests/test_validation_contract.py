from unittest import TestCase

from fastapi.testclient import TestClient

from app.main import app


class ValidationContractTests(TestCase):
    def test_bad_registration_returns_field_locations_without_echoing_input(self):
        with TestClient(app) as client:
            response = client.post('/api/v1/auth/register', json={
                'full_name': ' ', 'email': 'not-an-email', 'password': 'qa-shor',
            })
        self.assertEqual(response.status_code, 422)
        error = response.json()['error']
        self.assertEqual(error['code'], 'VALIDATION_ERROR')
        self.assertEqual({item['loc'][-1] for item in error['details']}, {'full_name', 'email', 'password'})
        self.assertTrue(all('input' not in item and 'ctx' not in item for item in error['details']))
        self.assertNotIn('qa-shor', response.text)

    def test_reset_token_maximum_and_password_minimum_are_enforced_together(self):
        with TestClient(app) as client:
            response = client.post('/api/v1/auth/reset-password', json={'token': 't' * 257, 'password': '1234567'})
        self.assertEqual(response.status_code, 422)
        details = response.json()['error']['details']
        self.assertEqual({(item['loc'][-1], item['type']) for item in details},
                         {('token', 'string_too_long'), ('password', 'string_too_short')})
