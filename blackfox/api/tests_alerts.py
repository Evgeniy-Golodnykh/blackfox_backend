import logging
from unittest import mock

from django.core.cache import cache
from django.test import RequestFactory, override_settings
from rest_framework.test import APITestCase

from api import alerts
from tgbot.models import TelegramAccount
from users.models import User


def make_user(name, role, telegram_id=None, **extra):
    user = User.objects.create_user(
        username=name, email=f'{name}@example.com', password='x' * 12,
        gender='female', role=role, **extra)
    if telegram_id:
        TelegramAccount.objects.create(user=user, telegram_id=telegram_id)
    return user


class Inline:
    """threading.Thread that runs at once, so the tests see the send."""

    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        # Inline shares the test transaction, unlike a real worker thread.
        with mock.patch('api.alerts.close_old_connections') as cleanup:
            self.target(*self.args)
            cleanup.assert_called_once_with()


@override_settings(TELEGRAM_BOT_TOKEN='t', TELEGRAM_NOTIFY_CHAT_ID='777')
@mock.patch('api.alerts.threading.Thread', Inline)
@mock.patch('tgbot.telegram_api.send_message')
class AlertTests(APITestCase):
    def setUp(self):
        cache.clear()
        make_user('boss', User.Roles.ADMIN, telegram_id=1)
        make_user('coach', User.Roles.COACH, telegram_id=2)
        make_user('anna', User.Roles.USER, telegram_id=3)

    def test_to_the_owners_chat_once_in_ten_minutes(self, send):
        alerts.alert('k', 'Ошибка')
        alerts.alert('k', 'Ошибка')
        alerts.alert('k', 'Ошибка')
        self.assertEqual([c.args[0] for c in send.call_args_list], ['777'])

    def test_repeats_are_counted_in_the_next_one(self, send):
        alerts.alert('k', 'Ошибка')
        alerts.alert('k', 'Ошибка')
        alerts.alert('k', 'Ошибка')
        with mock.patch('api.alerts.cache.add', return_value=True):
            alerts.alert('k', 'Ошибка')
        self.assertIn('ещё 2 раз', send.call_args_list[-1].args[1])

    def test_server_error_handler(self, send):
        request = RequestFactory().post('/api/things/?token=secret')
        request.user = User.objects.get(username='anna')
        try:
            {}['missing']
        except KeyError:
            logging.getLogger('django.request').error(
                'Internal Server Error', exc_info=True,
                extra={'request': request})
        text = send.call_args.args[1]
        self.assertIn('POST /api/things/', text)
        self.assertNotIn('secret', text)
        self.assertIn('KeyError', text)
        self.assertIn('tests_alerts.py', text)
        self.assertIn(f'id {request.user.pk}, user', text)
        self.assertNotIn('anna@example.com', text)

    def test_report_names(self, send):
        for name in ('one', 'two'):
            user = make_user(
                name, User.Roles.USER, first_name='Анна', last_name='Петрова'
            )
            self.client.force_authenticate(user)
            for _ in range(2):
                self.client.post(
                    '/api/client-errors/',
                    {'message': 'setPhotoOptions failed'},
                )
            text = send.call_args.args[1]
            self.assertIn(f'Анна Петрова · id {user.pk}, user', text)
            self.assertNotIn(user.email, text)
        self.assertEqual(send.call_count, 2)

    def test_app_report(self, send):
        response = self.client.post('/api/client-errors/', {
            'message': "TypeError: x is undefined",
            'stack': 'TypeError: x\n    at Stats (stats.js:10:5)',
            'path': '/stats', 'trail': ['/login', '/stats'],
            'action': 'Внести вес', 'platform': 'web · Telegram',
        }, format='json')
        self.assertEqual(response.status_code, 204)
        text = send.call_args.args[1]
        for part in ('x is undefined', '/stats', '«Внести вес»',
                     '/login → /stats', 'не вошёл', 'stats.js:10'):
            self.assertIn(part, text)

    def test_expired_token_still_reports(self, send):
        self.client.credentials(HTTP_AUTHORIZATION='Bearer broken')
        response = self.client.post('/api/client-errors/',
                                    {'message': 'Boom'}, format='json')
        self.assertEqual(response.status_code, 204)

    def test_browser_noise_is_dropped(self, send):
        self.client.post('/api/client-errors/', {
            'message': 'ResizeObserver loop limit exceeded'}, format='json')
        send.assert_not_called()


class NoTokenTests(APITestCase):
    @override_settings(TELEGRAM_BOT_TOKEN='')
    @mock.patch('tgbot.telegram_api.send_message')
    def test_nothing_without_a_bot(self, send):
        alerts.alert('k', 'Ошибка')
        send.assert_not_called()
