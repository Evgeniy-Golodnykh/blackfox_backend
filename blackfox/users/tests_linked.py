from unittest import mock

from django.test import override_settings
from rest_framework.test import APITestCase

from tgbot.models import NotificationSettings, TelegramAccount
from tgbot.tests import (
    BOT_TOKEN, SECRET, TG_ID, WEBHOOK_URL, make_init_data, make_user,
)
from users.models import User

LINKED = '/api/users/me/linked/'
ADD_COACH = '/api/users/me/linked/coach/'


def switch_url(pk):
    return f'/api/users/me/linked/{pk}/switch/'


@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN,
                   TELEGRAM_WEBHOOK_SECRET=SECRET)
class LinkedAccountTests(APITestCase):
    """A client who is a coach too: «Я ещё и тренер» makes a coach account
    tied to theirs — one sign-in, one tap between them, one Telegram."""

    def setUp(self):
        self.anna = make_user('anna', first_name='Анна', last_name='Ли')
        self.send = mock.patch('tgbot.onboarding.send_later').start()
        self.addCleanup(mock.patch.stopall)

    def add_coach(self, user=None):
        self.client.force_authenticate(user or self.anna)
        return self.client.post(ADD_COACH)

    def test_client_adds_a_coach_account(self):
        response = self.add_coach()

        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        coach = User.objects.get(pk=data['id'])
        self.assertEqual(coach.role, User.Roles.COACH)
        self.assertEqual(coach.owner, self.anna)
        self.assertEqual(coach.email, 'anna+coach@example.com')
        self.assertEqual(coach.username, 'anna_coach')
        self.assertEqual((coach.first_name, coach.last_name), ('Анна', 'Ли'))
        self.assertFalse(coach.has_usable_password())
        self.assertIsNotNone(coach.pd_consent_at)
        # The tokens are the coach account's.
        me = self.client_with(data['access']).get('/api/users/me/')
        self.assertEqual(me.json()['role'], 'coach')

    def client_with(self, access):
        self.client.force_authenticate(None)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')
        return self.client

    def test_only_once_and_only_for_a_client(self):
        self.assertEqual(self.add_coach().status_code, 201)
        again = self.add_coach()
        self.assertEqual(again.status_code, 400)
        self.assertIn('уже есть', again.json()['detail'])

        coach = make_user('olga', role=User.Roles.COACH)
        self.assertEqual(self.add_coach(coach).status_code, 400)
        linked = User.objects.get(owner=self.anna)
        self.assertEqual(self.add_coach(linked).status_code, 400)

    def test_both_see_each_other_and_switch_without_a_password(self):
        coach_id = self.add_coach().json()['id']
        coach = User.objects.get(pk=coach_id)

        self.client.force_authenticate(self.anna)
        mine = self.client.get(LINKED).json()
        self.assertEqual([a['id'] for a in mine['accounts']], [coach_id])
        self.assertFalse(mine['can_add_coach'])
        to_coach = self.client.post(switch_url(coach_id))
        self.assertEqual(to_coach.status_code, 200)
        self.assertEqual(to_coach.json()['role'], 'coach')
        self.assertIn('access', to_coach.json())

        self.client.force_authenticate(coach)
        theirs = self.client.get(LINKED).json()
        self.assertEqual([a['id'] for a in theirs['accounts']],
                         [self.anna.pk])
        back = self.client.post(switch_url(self.anna.pk))
        self.assertEqual(back.json()['username'], 'anna')

    def test_nobody_switches_into_someone_else(self):
        olga = make_user('olga')
        self.client.force_authenticate(olga)
        self.assertEqual(self.client.get(LINKED).json(),
                         {'accounts': [], 'can_add_coach': True,
                          'can_add_diary': False})
        self.assertEqual(
            self.client.post(switch_url(self.anna.pk)).status_code, 404)

    def test_a_blocked_account_cannot_be_switched_to(self):
        coach_id = self.add_coach().json()['id']
        User.objects.filter(pk=coach_id).update(is_active=False)
        self.client.force_authenticate(self.anna)
        self.assertEqual(self.client.post(switch_url(coach_id)).status_code,
                         404)

    def test_the_sign_in_stays_the_clients(self):
        self.add_coach()
        self.client.force_authenticate(None)
        response = self.client.post('/api/login/', {
            'email': 'anna@example.com', 'password': 'Str0ng-pass-123'},
            format='json')
        self.assertEqual(response.status_code, 200)

    def test_signup_with_a_taken_email_says_what_to_do(self):
        response = self.client.post('/api/signup/', {
            'email': 'Anna@example.com', 'username': 'anna2',
            'password': 'Str0ng-pass-123', 'confirm_password':
            'Str0ng-pass-123', 'first_name': 'Анна', 'last_name': 'Ли',
            'gender': 'female', 'role': 'coach', 'consent': True,
        }, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('Я ещё и тренер', response.json()['email'][0])

    # --- Telegram -------------------------------------------------------

    def test_the_coach_account_gets_the_clients_telegram(self):
        TelegramAccount.objects.create(user=self.anna, telegram_id=TG_ID,
                                       username='anna_tg')
        coach_id = self.add_coach().json()['id']
        row = TelegramAccount.objects.get(user_id=coach_id)
        self.assertEqual((row.telegram_id, row.username), (TG_ID, 'anna_tg'))

    def test_linking_later_reaches_both_and_others_are_still_refused(self):
        coach_id = self.add_coach().json()['id']
        self.client.force_authenticate(User.objects.get(pk=coach_id))
        response = self.client.post('/api/users/me/telegram/',
                                    {'init_data': make_init_data()},
                                    format='json')
        self.assertEqual(response.status_code, 204, response.content)
        self.assertEqual(
            set(TelegramAccount.objects.filter(telegram_id=TG_ID)
                .values_list('user_id', flat=True)),
            {self.anna.pk, coach_id})

        olga = make_user('olga')
        self.client.force_authenticate(olga)
        taken = self.client.post('/api/users/me/telegram/',
                                 {'init_data': make_init_data()},
                                 format='json')
        self.assertEqual(taken.status_code, 409)

    def test_mini_app_and_bot_answer_as_the_client(self):
        TelegramAccount.objects.create(user=self.anna, telegram_id=TG_ID)
        coach_id = self.add_coach().json()['id']
        self.client.force_authenticate(None)
        login = self.client.post('/api/auth/telegram/',
                                 {'init_data': make_init_data()},
                                 format='json')
        self.assertEqual(login.json()['username'], 'anna')

        self.client.post(WEBHOOK_URL, {'update_id': 1, 'message': {
            'text': '/stop', 'chat': {'id': TG_ID, 'type': 'private'},
            'from': {'id': TG_ID},
        }}, format='json', HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=SECRET)
        # /stop quiets both roles.
        for user_id in (self.anna.pk, coach_id):
            row = NotificationSettings.objects.get(user_id=user_id)
            self.assertFalse(row.daily_report)


@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN)
class CoachDiaryTests(APITestCase):
    url = LINKED + 'diary/'

    def test_roundtrip(self):
        coach = make_user('max', role=User.Roles.COACH)
        TelegramAccount.objects.create(user=coach, telegram_id=TG_ID)
        self.client.force_authenticate(coach)
        self.assertTrue(self.client.get(LINKED).json()['can_add_diary'])
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, 201)
        diary = User.objects.get(pk=response.json()['id'])
        self.assertEqual(diary.owner, coach)
        self.assertEqual(diary.role, User.Roles.USER)
        self.assertFalse(diary.has_usable_password())
        self.assertTrue(TelegramAccount.objects.filter(
            user=diary, telegram_id=TG_ID).exists())
        self.assertFalse(self.client.get(LINKED).json()['can_add_diary'])
        self.assertEqual(self.client.post(self.url).status_code, 400)
        self.assertEqual(coach.linked_accounts.count(), 1)
        self.client.force_authenticate(None)
        self.client.credentials(
            HTTP_AUTHORIZATION='Bearer ' + response.json()['access'])
        self.assertEqual(self.client.get('/api/users/me/').json()[
            'sign_in_email'], coach.email)
        self.assertEqual(
            self.client.post(switch_url(coach.pk)).status_code, 200)

    def test_no_nested_roles(self):
        user = make_user('anna')
        self.client.force_authenticate(user)
        self.assertEqual(self.client.post(self.url).status_code, 400)
        linked = self.client.post(ADD_COACH).json()['id']
        self.client.force_authenticate(User.objects.get(pk=linked))
        self.assertEqual(self.client.post(self.url).status_code, 400)

    def test_telegram_still_opens_coach(self):
        coach = make_user('max', role=User.Roles.COACH)
        TelegramAccount.objects.create(user=coach, telegram_id=TG_ID)
        self.client.force_authenticate(coach)
        self.assertEqual(self.client.post(self.url).status_code, 201)
        self.client.force_authenticate(None)
        login = self.client.post('/api/auth/telegram/',
                                 {'init_data': make_init_data()},
                                 format='json')
        self.assertEqual(login.json()['username'], coach.username)
