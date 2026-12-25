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

    def test_history_bounds(self):
        for offset in [-42, -35, -34, -29]:
            OwnWorkout.objects.create(
                user=self.user, done_on=START + timedelta(days=offset),
                kind='run', minutes=30, effort=5, done=True)
        facts = self.facts()
        self.assertIn('2026-11-16 — 2026-11-18: 2 занятий, 300', facts)
        self.assertNotIn('2026-11-09', facts)
        self.assertNotIn('450 ед.', facts)

    def test_plan_and_exercise(self):
        from programs.models import (
            Movement, ProgramDay, TrainingProgram, WorkoutLog,
        )

        Movement.objects.create(id=7777, key='fox-test', name='Тест тяги',
                                position=1, muscles=['спина'])
        day = ProgramDay.objects.create(
            program=TrainingProgram.objects.get(slug='hyrox'),
            day=777, minutes=45, effort=5)
        WorkoutLog.objects.create(
            user=self.user, day=day, done_on=START,
            actual_minutes=50, effort=7, exercises=[
                dict(name='fox-test', question='PRIVATE', unit='повт',
                     sets=[dict(value=8, kg=60)])])
        facts = self.facts('Все')
        self.assertIn('Тест тяги (спина)', facts)
        self.assertIn('повт [8], кг [60]', facts)
        self.assertIn('мин 50, RPE 7, план мин 45, план RPE 5', facts)
        self.assertNotIn('PRIVATE', facts)
        self.assertNotIn('Тест тяги', self.facts())

    def test_profile(self):
        from django.utils import timezone

        from aicoach.tests import diary
        from checkins.models import DailyCheckin
        from questionnaire.models import Questionnaire

        Questionnaire.objects.create(
            user=self.user, consent_at=timezone.now(), version=1,
            answers={'goal': 'Пробежать 10 км', 'health': ['PRIVATE']})
        diary(self.user, START)
        DailyCheckin.objects.create(user=self.user, date=START, sleep=2,
                                    wellbeing=2, stress=4, hunger=3)
        facts = self.facts()
        for expected in ('сон 2', '1690', 'Пробежать 10 км'):
            self.assertIn(expected, facts)
        self.assertNotIn('PRIVATE', facts)
        prefs = context.prefs_of(self.user)
        prefs.use_questionnaire = prefs.use_diary = False
        prefs.save()
        for hidden in ('сон 2', '1690', 'Пробежать 10 км'):
            self.assertNotIn(hidden, self.facts())

    @patch('aicoach.coach.today_of', return_value=START)
    @patch('aicoach.coach.complete', return_value='{"text":"Ответ"}')
    def test_home_api(self, call, today):
        OwnWorkout.objects.create(user=self.user, done_on=START
                                  - timedelta(weeks=5), kind='run',
                                  minutes=50, effort=5, done=True)
        message = ('Разбери мои тренировки за неделю с 2026-12-21 по '
                   '2026-12-27. Учитывай только выполненные занятия.')
        response = self.client.post('/api/ai/messages/', {'text': message})
        self.assertEqual(response.status_code, 201)
        system = call.call_args.args[2]
        self.assertIn('250 ед.', system)
        self.assertIn('нагрузка 360', system)
        self.assertNotIn('PRIVATE', system)

    def test_saved_goal(self):
        self.user.ai_memory.create(kind='routine', text='Цель — забег')
        self.user.ai_memory.create(kind='routine', text='PRIVATE')
        facts = self.facts()
        self.assertIn('Цель — забег', facts)
        self.assertNotIn('PRIVATE', facts)
