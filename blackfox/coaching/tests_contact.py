from datetime import date
from unittest import mock

from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APITestCase

from coaching.contact import parse_contact
from coaching.models import CoachClient
from questionnaire.models import Questionnaire
from tgbot.models import TelegramAccount
from training.models import Project
from users.models import User

SIGNUP = {
    'email': 'olga@example.com', 'username': 'olga1234',
    'password': 'Str0ng-pass-1', 'confirm_password': 'Str0ng-pass-1',
    'first_name': 'Ольга', 'last_name': 'Петрова', 'gender': 'female',
    'role': 'user', 'consent': True,
}


def make_user(name, role=User.Roles.USER):
    return User.objects.create_user(
        username=name, email=f'{name}@example.com',
        password='Str0ng-pass-123', role=role, gender='female',
    )


class ParseContactTests(APITestCase):
    def test_handles_links_and_phones(self):
        self.assertEqual(parse_contact('@anna_fit')['telegram'], 'anna_fit')
        self.assertEqual(parse_contact('anna_fit')['telegram'], 'anna_fit')
        self.assertEqual(parse_contact('https://t.me/anna_fit')['telegram'],
                         'anna_fit')
        self.assertEqual(parse_contact('8 (999) 123-45-67')['phone'],
                         '+79991234567')
        self.assertEqual(parse_contact('+7 999 123 45 67')['phone'],
                         '+79991234567')
        self.assertEqual(parse_contact('пишите в вк'),
                         {'telegram': None, 'phone': None})
        self.assertEqual(parse_contact(None),
                         {'telegram': None, 'phone': None})


class ContactsTests(APITestCase):
    def setUp(self):
        self.coach = make_user('coach', User.Roles.COACH)
        self.anna = make_user('anna')
        self.olga = make_user('olga')
        for client in (self.anna, self.olga):
            CoachClient.objects.create(coach=self.coach, client=client)
        Project.objects.create(
            user=self.anna, coach=self.coach, start_date=date.today(),
            start_weight=84, target_weight=75, target_calories=2000,
            target_carbohydrate=200, target_fat=70, target_fiber=25,
            target_protein=140, target_sugar=50,
        )

    def test_clients_carry_their_contact(self):
        Questionnaire.objects.create(
            user=self.anna, version=2, consent_at=timezone.now(),
            answers={'contact': '@anna_old'})
        TelegramAccount.objects.create(user=self.anna, telegram_id=1,
                                       username='anna_bot')
        Questionnaire.objects.create(
            user=self.olga, version=2, consent_at=timezone.now(),
            answers={'contact': '+7 999 123-45-67'})
        self.client.force_authenticate(self.coach)
        rows = {r['username']: r for r in
                self.client.get('/api/coach/clients/').json()}
        # The bot account wins over the questionnaire.
        self.assertEqual(rows['anna']['contact'],
                         {'telegram': 'anna_bot', 'phone': None})
        self.assertEqual(rows['olga']['contact'],
                         {'telegram': None, 'phone': '+79991234567'})

    def test_client_sees_coach_telegram(self):
        self.client.force_authenticate(self.anna)
        self.assertIsNone(self.client.get('/api/users/me/').json()[
            'coach_telegram'])
        TelegramAccount.objects.create(user=self.coach, telegram_id=2,
                                       username='coach_fox')
        self.assertEqual(self.client.get('/api/users/me/').json()[
            'coach_telegram'], 'coach_fox')


@mock.patch('djoser.email.ActivationEmail.send')
class SignupClaimTests(APITestCase):
    """The application sent from this device is linked at sign-up, so the
    first login may happen anywhere."""

    def setUp(self):
        cache.clear()

    def submit(self):
        response = self.client.post('/api/questionnaire/', {
            'version': 2, 'consent': True,
            'answers': {'full_name': 'Ольга', 'contact': '@olga_fit',
                        'gender': 'Женский'},
        }, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()

    def test_signup_links_the_application(self, _send):
        sent = self.submit()
        response = self.client.post(
            '/api/signup/', {**SIGNUP, 'claim_token': sent['claim_token']},
            format='json')
        self.assertEqual(response.status_code, 201, response.content)
        questionnaire = Questionnaire.objects.get(pk=sent['id'])
        self.assertEqual(questionnaire.user.username, 'olga1234')
        self.assertEqual(questionnaire.claim_token_hash, '')

    def test_bad_or_missing_token_still_signs_up(self, _send):
        sent = self.submit()
        for extra in ({}, {'claim_token': 'nope'}):
            User.objects.filter(username='olga1234').delete()
            response = self.client.post('/api/signup/', {**SIGNUP, **extra},
                                        format='json')
            self.assertEqual(response.status_code, 201, response.content)
        self.assertIsNone(Questionnaire.objects.get(pk=sent['id']).user)
