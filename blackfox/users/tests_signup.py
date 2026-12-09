from unittest import mock

from rest_framework.test import APITestCase

from users.models import User

PAYLOAD = {
    'email': 'anna@example.com', 'username': 'anna1234',
    'password': 'Str0ng-pass-1', 'confirm_password': 'Str0ng-pass-1',
    'first_name': 'Анна', 'last_name': 'Петрова', 'gender': 'female',
    'role': 'user',
}


@mock.patch('djoser.email.ActivationEmail.send')
class SignupConsentTests(APITestCase):
    """The personal-data consent box at sign-up (152-FZ)."""

    def test_no_account_without_consent(self, _send):
        for extra in ({}, {'consent': False}):
            response = self.client.post('/api/signup/', {**PAYLOAD, **extra},
                                        format='json')
            self.assertEqual(response.status_code, 400)
            self.assertIn('consent', response.json())
        self.assertFalse(User.objects.exists())

    def test_consent_is_kept_with_its_time(self, _send):
        response = self.client.post('/api/signup/',
                                    {**PAYLOAD, 'consent': True},
                                    format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertIsNotNone(User.objects.get().pd_consent_at)
