from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from coaching.friends import code_for, user_from_code
from coaching.models import CoachClient, Referral
from training.models import Project

User = get_user_model()


def make_user(username, role=User.Roles.USER, **extra):
    return User.objects.create_user(
        username=username, email=f'{username}@example.com',
        password='Str0ng-pass-1', gender=User.Gender.FEMALE, role=role,
        **extra)


def give_plan(user, coach):
    Project.objects.create(
        user=user, coach=coach, start_date=timezone.localdate(),
        start_weight=84, target_weight=75, target_calories=2000,
        target_carbohydrate=210, target_fat=70, target_fiber=25,
        target_protein=140, target_sugar=50,
    )


class CodeTests(TestCase):

    def test_round_trip_and_forgery(self):
        anna = make_user('anna')
        code = code_for(anna)
        self.assertEqual(user_from_code(code), anna)
        self.assertEqual(user_from_code(code.upper()), anna)
        self.assertIsNone(user_from_code(code[:-1] + 'x'))
        self.assertIsNone(user_from_code('zz'))
        self.assertIsNone(user_from_code(''))
        self.assertIsNone(user_from_code(code_for(
            make_user('coach', User.Roles.COACH))))


@mock.patch('tgbot.onboarding.send_later')
class FriendApiTests(TestCase):

    def setUp(self):
        self.coach = make_user('coach', User.Roles.COACH, first_name='Олег')
        self.anna = make_user('anna', first_name='Анна', last_name='Котова')
        give_plan(self.anna, self.coach)
        self.code = code_for(self.anna)

    def as_user(self, user):
        api = APIClient()
        api.force_authenticate(user)
        return api

    def test_public_card(self, _send):
        data = APIClient().get(f'/api/friends/invite/{self.code}/').json()
        self.assertEqual(data['name'], 'Анна')
        self.assertEqual(data['coach']['first_name'], 'Олег')
        self.assertNotIn('email', data['coach'])
        self.assertEqual(APIClient().get(
            '/api/friends/invite/abc123/').status_code, 404)

    def test_friend_joins_the_coach_and_is_listed(self, send):
        kate = make_user('kate', first_name='Катя', last_name='Иванова')
        response = self.as_user(kate).post('/api/friends/join/',
                                           {'code': self.code})
        self.assertEqual(response.json()['coach']['first_name'], 'Олег')
        self.assertTrue(response.json()['joined'])
        self.assertTrue(CoachClient.objects.filter(
            client=kate, coach=self.coach).exists())
        self.assertEqual(send.call_count, 2)  # the coach and Anna
        texts = [call.args[1](call.args[0])[0] for call in send.call_args_list]
        self.assertTrue(any(t.startswith('Катя И. пришла по вашей ссылке')
                            for t in texts))
        self.assertTrue(any('по приглашению вашего клиента Анна К.' in t
                            for t in texts))

        data = self.as_user(self.anna).get('/api/friends/').json()
        self.assertTrue(data['url'].endswith(f'/i/{self.code}'))
        self.assertEqual(data['coach']['first_name'], 'Олег')
        self.assertEqual((data['count'], data['active']), (1, 0))
        self.assertEqual(data['friends'][0]['name'], 'Катя И.')
        self.assertEqual(data['friends'][0]['status'], 'waiting')

        give_plan(kate, self.coach)
        data = self.as_user(self.anna).get('/api/friends/').json()
        self.assertEqual(data['friends'][0]['status'], 'active')

    def test_once_not_self_not_old(self, _send):
        kate = make_user('kate')
        api = self.as_user(kate)
        api.post('/api/friends/join/', {'code': self.code})
        self.assertFalse(api.post('/api/friends/join/',
                                  {'code': self.code}).json()['joined'])
        self.assertFalse(self.as_user(self.anna).post(
            '/api/friends/join/', {'code': self.code}).json()['joined'])
        old = make_user('old')
        User.objects.filter(pk=old.pk).update(
            date_joined=timezone.now() - timedelta(days=30))
        old.refresh_from_db()
        self.assertFalse(self.as_user(old).post(
            '/api/friends/join/', {'code': self.code}).json()['joined'])
        self.assertEqual(Referral.objects.count(), 1)

    def test_friend_with_another_coach_still_counts(self, _send):
        other = make_user('other', User.Roles.COACH)
        kate = make_user('kate')
        CoachClient.objects.create(client=kate, coach=other)
        data = self.as_user(kate).post('/api/friends/join/',
                                       {'code': self.code}).json()
        self.assertEqual((data['joined'], data['coach']), (True, None))
        self.assertEqual(kate.coach_link.coach, other)

    def test_inviter_without_coach(self, _send):
        ivan = make_user('ivan')
        kate = make_user('kate')
        data = self.as_user(kate).post('/api/friends/join/',
                                       {'code': code_for(ivan)}).json()
        self.assertEqual((data['joined'], data['coach']), (True, None))

    def test_coach_has_no_friends_page(self, _send):
        self.assertEqual(self.as_user(self.coach).get(
            '/api/friends/').status_code, 403)


@override_settings(TELEGRAM_BOT_TOKEN='1:x', TELEGRAM_WEBHOOK_SECRET='s',
                   APP_BASE_URL='https://app.example.test')
class BotFriendLinkTests(TestCase):

    def start(self, text):
        return APIClient().post('/api/telegram/webhook/', {
            'update_id': 1, 'message': {
                'text': text, 'chat': {'id': 42, 'type': 'private'},
                'from': {'id': 42}},
        }, format='json', HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN='s').json()

    def test_opens_the_friend_page(self):
        anna = make_user('anna', first_name='Анна')
        code = code_for(anna)
        body = self.start(f'/start friend_{code}')
        self.assertTrue(body['text'].startswith('Анна зовёт вас в BLACK FOX'))
        url = body['reply_markup']['inline_keyboard'][0][0]['web_app']['url']
        self.assertEqual(url, f'https://app.example.test/i/{code}')
        self.assertIn('Ссылка-приглашение недействительна',
                      self.start('/start friend_zzzzzzz')['text'])
