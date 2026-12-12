import datetime as dt
from unittest import mock

from django.contrib.auth.tokens import default_token_generator
from django.core.cache import cache
from django.utils import timezone
from djoser.utils import encode_uid
from rest_framework.test import APITestCase

from api.cron import delete_inactive_users
from users.models import User

SIGNUP = {
    'email': 'anna@example.com', 'username': 'anna1234',
    'password': 'Str0ng-pass-1', 'confirm_password': 'Str0ng-pass-1',
    'first_name': 'Анна', 'last_name': 'Петрова', 'gender': 'female',
    'role': 'user', 'consent': True,
}


def link_of(user):
    return {'uid': encode_uid(user.pk),
            'token': default_token_generator.make_token(user)}


@mock.patch('users.confirm.ActivationEmail.send')
class ConfirmLaterTests(APITestCase):
    """In right away after sign-up; the e-mail is confirmed later."""

    def setUp(self):
        cache.clear()

    def sign_up(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post('/api/signup/', SIGNUP,
                                        format='json')
        self.assertEqual(response.status_code, 201, response.content)
        return User.objects.get(email=SIGNUP['email'])

    def test_logs_in_right_away_and_gets_the_letter(self, send):
        with mock.patch('users.confirm.threading.Thread') as thread:
            user = self.sign_up()
            thread.assert_called_once()
            thread.call_args.kwargs['target']()
        send.assert_called_once_with([SIGNUP['email']])
        self.assertTrue(user.is_active)
        self.assertFalse(user.email_confirmed)
        login = self.client.post('/api/login/', {
            'email': SIGNUP['email'], 'password': SIGNUP['password']})
        self.assertEqual(login.status_code, 200)
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {login.json()['access']}")
        me = self.client.get('/api/users/me/').json()
        self.assertFalse(me['email_confirmed'])

    def test_a_failing_mail_server_doesnt_break_sign_up(self, send):
        send.side_effect = OSError
        with mock.patch('users.confirm.threading.Thread') as thread:
            self.sign_up()
            thread.call_args.kwargs['target']()  # logged, not raised

    def test_link_confirms_and_twice_is_fine(self, send):
        user = self.sign_up()
        for _ in range(2):
            response = self.client.post('/api/users/activation/',
                                        link_of(user))
            self.assertEqual(response.status_code, 204)
        user.refresh_from_db()
        self.assertTrue(user.email_confirmed)

    def test_bad_link(self, send):
        response = self.client.post('/api/users/activation/',
                                    {'uid': 'xx', 'token': 'yy'})
        self.assertEqual(response.status_code, 400)

    def test_link_doesnt_unblock(self, send):
        user = self.sign_up()
        user.is_active = False
        user.date_joined = timezone.now() - dt.timedelta(days=30)
        user.save()
        self.client.post('/api/users/activation/', link_of(user))
        user.refresh_from_db()
        self.assertFalse(user.is_active)

    def test_resend_once_a_minute(self, send):
        user = self.sign_up()
        self.client.force_authenticate(user)
        url = '/api/users/me/confirm-email/'
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.post(url).status_code, 204)
        self.assertEqual(self.client.post(url).status_code, 429)

    def test_new_email_waits_for_its_link_but_stays_logged_in(self, send):
        user = self.sign_up()
        user.email_confirmed = True
        user.save()
        self.client.force_authenticate(user)
        response = self.client.patch('/api/users/me/',
                                     {'email': 'new@example.com'})
        self.assertEqual(response.status_code, 200, response.content)
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertFalse(user.email_confirmed)


class NightlyCleanupTests(APITestCase):
    def make(self, name, active, confirmed):
        user = User.objects.create_user(
            username=name, email=f'{name}@example.com', password='x' * 12,
            gender='female', is_active=active)
        User.objects.filter(pk=user.pk).update(
            email_confirmed=confirmed,
            date_joined=timezone.now() - dt.timedelta(days=10))

    def test_blocked_accounts_stay(self):
        self.make('blocked', active=False, confirmed=True)
        self.make('pending', active=False, confirmed=False)
        self.make('fresh', active=True, confirmed=False)
        delete_inactive_users()
        self.assertEqual(
            sorted(User.objects.values_list('username', flat=True)),
            ['blocked', 'fresh'])
