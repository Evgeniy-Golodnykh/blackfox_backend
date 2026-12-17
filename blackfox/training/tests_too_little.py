from rest_framework.test import APITestCase

from checkins.models import DailyCheckin
from coaching.tests import User, make
from coaching.tests_attention import day, food, plan
from training.models import HintPause

COACH_URL = '/api/calories/anna/too-little/'
MINE_URL = '/api/calories/mine/too-little/'


class TooLittleTests(APITestCase):

    def setUp(self):
        self.fox = make('fox', User.Roles.COACH)
        self.wolf = make('wolf', User.Roles.COACH)
        self.anna = make('anna')
        self.project = plan(self.anna, self.fox, start=80, target=70)
        self.client.force_authenticate(self.fox)

    def week(self, eaten=1200, days=7, weight=0):
        for back in range(1, days + 1):
            food(self.anna, back, calories=eaten, weight=weight)

    def weights(self, before, now):
        for back in range(0, 14):
            food(self.anna, back, calories=1950,
                 weight=now if back < 7 else before)

    def get(self):
        return self.client.get(COACH_URL).json()

    def kinds(self):
        rows = self.client.get('/api/coach/attention/').json()
        return [x['kind'] for r in rows for x in r['reasons']]

    def test_far_below_the_plan(self):
        self.week()
        DailyCheckin.objects.create(user=self.anna, date=day(1), sleep=3,
                                    wellbeing=3, stress=3, hunger=5)
        data = self.get()
        self.assertEqual(data['state'], 'alert')
        self.assertTrue(data['food']['low'])
        self.assertEqual((data['food']['average'], data['food']['target']),
                         (1200, 2000))
        self.assertEqual(data['food']['days'][-1],
                         {'date': day(1).isoformat(), 'calories': 1200})
        self.assertIsNone(data['weight'])
        self.assertEqual(data['hunger'], {'strong': 1, 'of': 1})
        self.assertIn('low', self.kinds())

    def test_quiet_at_the_edge_and_with_a_patchy_diary(self):
        for eaten, days in ((1400, 7), (1200, 4)):
            with self.subTest(eaten=eaten, days=days):
                self.anna.food_diary.all().delete()
                self.week(eaten, days)
                self.assertEqual(self.get(), {'state': 'quiet'})
                self.assertNotIn('low', self.kinds())

    def test_today_is_still_being_eaten(self):
        self.week(days=4)
        food(self.anna, 0, calories=200)
        self.assertEqual(self.get(), {'state': 'quiet'})

    def test_days_before_the_plan_do_not_count(self):
        self.week()
        self.project.start_date = day(4)
        self.project.save()
        self.assertEqual(self.get(), {'state': 'quiet'})

    def test_weight_goes_too_fast(self):
        self.weights(80, 79)
        data = self.get()
        self.assertFalse(data['food']['low'])
        self.assertEqual(data['weight'],
                         {'rate': -1.0, 'planned': -0.4, 'fast': True})
        self.assertIn('fast', self.kinds())

    def test_weight_on_pace_first_weeks_and_gaining_are_quiet(self):
        self.weights(80, 79.3)
        self.assertEqual(self.get(), {'state': 'quiet'})
        self.anna.food_diary.all().delete()
        self.weights(80, 79)
        self.project.start_date = day(26)
        self.project.save()
        self.assertEqual(self.get(), {'state': 'quiet'})
        self.project.start_date = day(27)
        self.project.save()
        self.assertEqual(self.get()['state'], 'alert')
        self.project.target_weight = 90
        self.project.save()
        self.assertEqual(self.get(), {'state': 'quiet'})

    def test_coach_answers_and_it_is_quiet_for_a_week(self):
        self.week()
        self.assertEqual(self.client.post(COACH_URL).json(),
                         {'state': 'quiet'})
        self.assertEqual(self.get(), {'state': 'quiet'})
        self.assertNotIn('low', self.kinds())
        HintPause.objects.update(since=day(7))
        self.assertEqual(self.get()['state'], 'alert')

    def test_only_the_plans_coach(self):
        self.client.force_authenticate(self.wolf)
        self.assertEqual(self.client.get(COACH_URL).status_code, 403)
        self.assertEqual(self.client.post(COACH_URL).status_code, 403)
        self.client.force_authenticate(self.anna)
        self.assertEqual(self.client.get(COACH_URL).status_code, 403)

    def test_client_sees_it_for_a_day_and_not_for_a_week(self):
        self.week()
        self.client.force_authenticate(self.anna)
        for _ in range(2):
            self.assertEqual(self.client.get(MINE_URL).json(),
                             {'show': True})
        HintPause.objects.update(since=day(1))
        self.assertEqual(self.client.get(MINE_URL).json(), {'show': False})
        HintPause.objects.update(since=day(7))
        self.assertEqual(self.client.get(MINE_URL).json(), {'show': True})
        self.client.post(MINE_URL)
        self.assertEqual(self.client.get(MINE_URL).json(), {'show': False})
        # The coach's own signal doesn't depend on it.
        self.client.force_authenticate(self.fox)
        self.assertEqual(self.get()['state'], 'alert')

    def test_client_without_a_plan_or_eating_by_it(self):
        self.week(eaten=1900)
        self.client.force_authenticate(self.anna)
        self.assertEqual(self.client.get(MINE_URL).json(), {'show': False})
        self.client.force_authenticate(self.wolf)
        self.assertEqual(self.client.get(MINE_URL).json(), {'show': False})
        self.assertEqual(self.client.post(MINE_URL).status_code, 200)
        self.assertFalse(HintPause.objects.exists())

    def test_no_new_norm_while_the_client_eats_far_below_it(self):
        # Two weeks at the plan, the last one far below; the weight stands.
        for back in range(1, 22):
            food(self.anna, back, calories=1250 if back < 8 else 2250,
                 weight=80)
        url = '/api/calories/anna/'
        self.assertEqual(self.client.get(url).json(), {'state': 'quiet'})
        self.anna.food_diary.filter(
            date__gte=day(7)).update(calories_actual=1950)
        self.assertEqual(self.client.get(url).json()['state'], 'offer')
