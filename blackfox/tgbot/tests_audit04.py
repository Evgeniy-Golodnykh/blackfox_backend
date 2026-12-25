from datetime import timedelta
from unittest.mock import patch

from rest_framework.test import APITestCase

from activity.models import ActivityDay
from aicoach import dynamics, week_review
from checkins.models import DailyCheckin
from programs.models import OwnWorkout
from programs.tests import START, make
from recap.stats import near_norm, workouts_part
from tgbot import cards, digest
from training.models import FoodDiary


class CrossChecks(APITestCase):
    def setUp(self):
        self.user = make('audit04')
        self.client.force_authenticate(self.user)
        self.end = START + timedelta(days=6)

    def test_food(self):
        for i, (actual, target) in enumerate(
                [(100, 100), (120, 160), (0, 100), (None, 100)]):
            entry = FoodDiary.objects.create(
                user=self.user, date=START + timedelta(days=i),
                calories_actual=1800, calories_target=2000,
                protein_actual=actual, protein_target=target)
        self.assertFalse(near_norm(entry))
        data = cards.week_card(self.user, self.end + timedelta(days=1))
        self.assertEqual(data['proteinDays'], 1)
        self.assertEqual(data['inNorm'], 4)
        week = dynamics.analyse(self.user, self.end)['weeks'][-1]
        self.assertEqual(round(week['protein']), data['avg']['protein'])
        self.assertEqual(week['calories'], data['avg']['calories'])

    def test_energy(self):
        for i in range(2):
            FoodDiary.objects.create(user=self.user, calories_actual=1700,
                                     date=START + timedelta(days=i))
            ActivityDay.objects.create(user=self.user, calories_burned=2000,
                                       date=self.end if i else START)
        energy = cards.energy_of(self.user, FoodDiary.objects.all())
        week = dynamics.analyse(self.user, self.end)['weeks'][-1]
        self.assertEqual(energy['balance'], -300)
        self.assertEqual(week['balance'], -300)

    @patch('programs.load.local_today', return_value=START)
    def test_training(self, clock):
        for offset, done in [(0, True), (0, False), (1, True)]:
            OwnWorkout.objects.create(
                user=self.user, kind='run', done_on=START + timedelta(offset),
                done=done, minutes=45, effort=6)
        for url in ('', '?scope=all', '?scope=own'):
            response = self.client.get('/api/training/load/' + url)
            weeks = response.json()['weeks']
            self.assertEqual(sum(w['fact'] or 0 for w in weeks), 270)
        with self.settings(AI_TRAINING=True):
            facts = week_review.facts(self.user, START, START, 'Все')
            self.assertIn('нагрузка 270 ед.', facts[1])
        rows = cards.workouts_between(self.user, START, START)
        self.assertEqual(len(rows), 1)
        self.assertEqual(workouts_part(self.user, START, START)['count'], 1)

    def test_weight(self):
        for weeks in [0, 2]:
            DailyCheckin.objects.create(
                user=self.user, date=START - timedelta(weeks=weeks),
                weight=80, sleep=3, stress=2, wellbeing=3, hunger=3)
        FoodDiary.objects.create(user=self.user, date=START, weight_actual=79)
        self.assertEqual(digest.weights_by_date(self.user, START, START),
                         {START: 79})
        block = cards.weight_block(self.user, self.end)
        self.assertNotIn('prevAvg', block)
        summary = dynamics.week_lines(dynamics.analyse(self.user, self.end))
        self.assertNotIn('−1', summary[-1])

    def test_goals(self):
        data = dict(days=[], weight=dict(avg=80.2, prevAvg=80))
        self.assertIsNone(cards.week_win(dict(data, goal='keep')))
        self.assertEqual(cards.week_win(dict(data, goal='gain'))[0], 'weight')
        data['weight']['avg'] = 79.8
        self.assertIsNone(cards.week_win(dict(data, goal='gain')))
        self.assertEqual(cards.week_win(dict(data, goal='lose'))[0], 'weight')

    def test_partial_plan(self):
        for i, target in enumerate([2000, None]):
            FoodDiary.objects.create(
                user=self.user, date=START + timedelta(days=i),
                calories_actual=1800 + 800 * i, calories_target=target)
        data = cards.week_card(self.user, START + timedelta(days=7))
        self.assertEqual(data['avg']['calories'], 2200)
        self.assertEqual(data['plannedActual'], 1800)
        self.assertEqual(data['plannedDays'], 1)

    def test_single_weight(self):
        readings = {START: 79, START - timedelta(days=7): 80}
        result = dynamics.energy_vs_scale({}, {}, readings, START, self.end)
        self.assertIsNone(result['scale'])
