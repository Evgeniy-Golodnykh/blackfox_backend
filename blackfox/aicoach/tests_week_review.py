from datetime import date, timedelta
from unittest.mock import patch

from django.test import override_settings
from rest_framework.test import APITestCase

from aicoach import context, week_review
from aicoach.tests import make_user
from programs.models import OwnWorkout

START = date(2026, 12, 21)
ASK = ('Разбери неделю 2026-12-21 — 2026-12-27. Раздел «Все». '
       'Выполнено занятий: 1, нагрузка: 360 ед. '
       'Учитывай только выполненные тренировки этого раздела.')


@override_settings(AI_PROVIDER='fake', AI_BETA_USERS='', AI_TRAINING=True)
class ReviewTests(APITestCase):
    def setUp(self):
        self.user = make_user('runner')
        self.client.force_authenticate(self.user)
        for offset, done in [(0, True), (-7, True), (-1, True),
                             (1, False), (6, True)]:
            OwnWorkout.objects.create(
                user=self.user, done_on=START + timedelta(days=offset),
                kind='run', minutes=60, effort=6, done=done, note='PRIVATE')

    def facts(self, scope='Свои'):
        return ' '.join(week_review.facts(
            self.user, START + timedelta(days=2), START, scope))

    def test_completed_and_comparable_only(self):
        for scope in ['Все', 'Свои']:
            facts = self.facts(scope)
            self.assertIn('Занятий 1, нагрузка 360', facts)
            self.assertIn('прошлой недели: 1 занятий, 360', facts)
            self.assertIn('RPE 6', facts)
            self.assertNotIn('PRIVATE', facts)
        self.assertNotIn('360', self.facts('Missing program'))

    def test_privacy(self):
        prefs = context.prefs_of(self.user)
        prefs.use_programs = False
        prefs.save()
        self.assertNotIn('360', self.facts())

    def test_home_and_unrelated(self):
        home = ('Разбери мои тренировки за неделю с 2026-12-21 по '
                '2026-12-27. Учитывай только выполненные занятия.')
        self.assertEqual(week_review.requested(home), (START, 'Все'))
        self.assertIsNone(week_review.requested('Разбери мою динамику'))
        self.assertIsNone(week_review.requested(ASK.replace('12-27', '12-31')))

    @override_settings(AI_TRAINING=False)
    @patch('aicoach.coach.complete', return_value='{"text":"Ответ"}')
    def test_explicit_only(self, call):
        response = self.client.post('/api/ai/messages/', {'text': ASK})
        self.assertEqual(response.status_code, 201)
        system, messages = call.call_args.args[2:4]
        self.assertEqual(messages, [{'role': 'user', 'content': ASK}])
        self.assertNotIn('Тренировки не разбирай', system)
        self.assertIn('Восстановление', system)
        self.assertNotIn('RPE 6', system)
