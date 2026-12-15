from datetime import timedelta
from unittest import mock

from django.test import override_settings
from rest_framework.test import APITestCase

from programs.models import (
    OwnWorkout, ProgramAuthor, ProgramDay, ProgramEnrollment,
    TrainingProgram, WorkoutLog,
)
from programs.tests import START, make
from programs.tests_personal import coach

URL = '/api/training/load/'
DAYS = (1, 3, 5, 8, 10, 12, 15, 17, 19)


def at(day):
    return mock.patch('programs.load.local_today',
                      return_value=START + timedelta(days=day - 1))


class LoadTests(APITestCase):

    def setUp(self):
        self.program = TrainingProgram.objects.get(slug='hyrox')
        self.days = {d: ProgramDay.objects.create(
            program=self.program, day=d, title=f'День {d}', base='x',
            effort=6, minutes=60) for d in DAYS}
        self.anna = make('anna')
        self.enrollment = ProgramEnrollment.objects.create(
            user=self.anna, program=self.program, started_on=START,
            paid_until=START + timedelta(days=900))
        self.client.force_authenticate(self.anna)

    def log(self, day, effort):
        WorkoutLog.objects.create(
            user=self.anna, day=self.days[day], effort=effort,
            done_on=START + timedelta(days=day - 1))

    def test_signals(self):
        for d in DAYS[:6]:
            self.log(d, 6)
        for d in DAYS[6:]:
            self.log(d, 9)  # planned 6: harder
        with at(21):
            data = self.client.get(URL).json()
        self.assertEqual((data['done'], data['planned']), (9, 9))
        self.assertEqual(data['dots'], [[], [True] * 3, [True] * 3,
                                        [True] * 3])
        self.assertEqual((data['week_load'], data['last_load']), (1620, 1080))
        self.assertEqual(data['change'], 50)
        self.assertEqual(data['tolerance'],
                         {'state': 'harder', 'client': 9, 'plan': 6})
        self.assertEqual(data['alerts'], [{'kind': 'spike', 'pct': 50}])
        weeks = {w['start']: w for w in data['weeks']}
        third = weeks[str(START + timedelta(days=14))]
        self.assertEqual((third['plan'], third['fact'], third['effort']),
                         (1080, 1620, 9.0))
        # Weeks ahead have a plan, no fact.
        self.assertIsNone(data['weeks'][-1]['fact'])

    def test_missed_and_unanswered(self):
        self.log(1, None)
        with at(12):
            data = self.client.get(URL).json()
        self.assertEqual(data['alerts'], [{'kind': 'missed', 'count': 4}])
        self.assertIsNone(data['tolerance'])
        self.assertFalse(data['rated'])
        # Not answered: the plan's heaviness stands in.
        first = {w['start']: w for w in data['weeks']}[str(START)]
        self.assertEqual(first['fact'], 360)

    def test_closed_days_are_not_missed(self):
        # The free week only: days 8, 10, 12 are behind the paywall.
        self.enrollment.paid_until = None
        self.enrollment.save()
        for d in (1, 3, 5):
            self.log(d, 6)
        with at(14):
            data = self.client.get(URL).json()
        self.assertEqual((data['done'], data['planned']), (3, 3))
        self.assertEqual(data['alerts'], [])

    def test_old_news_is_no_news(self):
        for d in DAYS:
            self.log(d, 9)
        with at(60):
            data = self.client.get(URL).json()
        self.assertIsNone(data['tolerance'])
        self.assertEqual(data['alerts'], [])

    def test_a_weeks_workouts(self):
        self.log(8, 9)
        WorkoutLog.objects.update(result='82 кг', note='Спина забилась')
        OwnWorkout.objects.create(user=self.anna, kind='run', done=True,
                                  done_on=START + timedelta(days=8))
        with at(12):
            rows = self.client.get(
                URL + 'week/',
                {'start': str(START + timedelta(days=9))}).json()
            bad = self.client.get(URL + 'week/', {'start': 'вчера'})
        self.assertEqual([(r['kind'], r['done'], r['plan'], r['effort'])
                          for r in rows],
                         [('program', True, 6, 9), ('own', True, None, None),
                          ('program', False, 6, None),
                          ('program', False, 6, None)])
        self.assertEqual((rows[0]['title'], rows[0]['result'],
                          rows[0]['note']),
                         ('День 8', '82 кг', 'Спина забилась'))
        self.assertEqual(bad.status_code, 400)
        self.client.force_authenticate(coach('wolf'))
        self.assertEqual(self.client.get(
            URL + 'week/', {'user': 'anna', 'start': str(START)}
        ).status_code, 403)

    def test_whole_program(self):
        with at(10):
            data = self.client.get(URL, {'period': 'all'}).json()
        self.assertTrue(data['has_program'])
        self.assertEqual([w['start'] for w in data['weeks']],
                         [str(START + timedelta(days=d)) for d in (0, 7, 14)])
        self.assertEqual([w['fact'] for w in data['weeks']], [0, 0, None])
        # A long one: half a year at most, this week among them.
        ProgramDay.objects.create(program=self.program, day=700,
                                  title='Далеко', base='x')
        with at(300):
            weeks = self.client.get(URL, {'period': 'all'}).json()['weeks']
        self.assertEqual(len(weeks), 26)
        self.assertIsNotNone(weeks[0]['fact'])
        self.assertIsNone(weeks[-1]['fact'])

    def test_only_the_clients_coach(self):
        self.client.force_authenticate(coach('fox'))
        with at(5):
            self.assertEqual(self.client.get(
                URL, {'user': 'anna'}).status_code, 403)


class InsightsTests(APITestCase):

    def setUp(self):
        self.program = TrainingProgram.objects.get(slug='hyrox')
        self.one = ProgramDay.objects.create(program=self.program, day=1,
                                             title='Ноги', base='x')
        self.eight = ProgramDay.objects.create(program=self.program, day=8,
                                               title='Бег', base='x')
        self.fox = coach('fox')
        ProgramAuthor.objects.create(program=self.program, user=self.fox)
        for i in range(4):
            user = make(f'c{i}')
            ProgramEnrollment.objects.create(user=user, program=self.program,
                                             started_on=START)
            WorkoutLog.objects.create(user=user, day=self.one, effort=9,
                                      done_on=START)
            if i == 0:
                WorkoutLog.objects.create(
                    user=user, day=self.eight, effort=5,
                    done_on=START + timedelta(days=7))
        self.client.force_authenticate(self.fox)

    def test_where_they_stop_and_the_hardest_day(self):
        with mock.patch('programs.load.local_today',
                        return_value=START + timedelta(days=13)):
            data = self.client.get(
                '/api/admin/programs/hyrox/insights/').json()
        self.assertEqual(data['weeks'], [
            {'week': 1, 'came': 4, 'active': 4},
            {'week': 2, 'came': 4, 'active': 1}])
        self.assertEqual(data['drop'], {'week': 2, 'pct': 75})
        self.assertEqual(data['hardest'], [
            {'day': 1, 'title': 'Ноги', 'hard': 100, 'skip': 0}])
        self.client.force_authenticate(coach('wolf'))
        self.assertEqual(self.client.get(
            '/api/admin/programs/hyrox/insights/').status_code, 403)


@override_settings(AI_PROVIDER='fake')
class EstimateTests(APITestCase):

    def test_fox_guesses_the_day(self):
        fox = coach('fox')
        ProgramAuthor.objects.create(
            program=TrainingProgram.objects.get(slug='hyrox'), user=fox)
        self.client.force_authenticate(fox)
        data = self.client.post('/api/admin/programs/hyrox/estimate/', {
            'title': 'Ноги', 'text': '• Присед 5×5 85%\n• Тяга 4×8'},
            format='json').json()
        self.assertEqual((data['effort'], data['minutes']), (8, 32))
        self.assertTrue(data['why'])
