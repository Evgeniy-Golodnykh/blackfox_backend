from datetime import timedelta

from django.utils import timezone
from rest_framework.test import APITestCase

from coaching.tests import User, make
from coaching.tests_attention import day, food, plan
from course.progress import local_today
from cycles.models import PeriodEntry
from questionnaire.models import Questionnaire
from training import calories
from training.manual import targets_of
from training.models import PlanChange


class CalorieReviewTests(APITestCase):

    def setUp(self):
        self.fox = make('fox', User.Roles.COACH)
        self.wolf = make('wolf', User.Roles.COACH)
        self.anna = make('anna')
        self.anna.gender = 'female'
        self.anna.save()
        self.project = plan(self.anna, self.fox, start=76, target=65)
        self.today = local_today(self.anna)
        self.client.force_authenticate(self.fox)

    def days(self, weekly=0.0, eaten=1950, skip=()):
        for back in range(0, 21):
            if back not in skip:
                food(self.anna, back, calories=eaten,
                     weight=75 - weekly * (20 - back) / 7)

    def get(self):
        return self.client.get('/api/calories/anna/').json()

    def post(self, **data):
        return self.client.post('/api/calories/anna/', data, format='json')

    def answers(self, **extra):
        answers = {'age': '30', 'height': '170', 'gender': 'Женский',
                   'health': ['Нет'], 'eating_disorder': 'Нет', **extra}
        Questionnaire.objects.create(user=self.anna, version=1,
                                     consent_at=timezone.now(),
                                     answers=answers)

    def test_a_standing_weight_gets_a_small_step_down(self):
        self.days()
        data = self.get()
        self.assertEqual(data['state'], 'offer')
        self.assertFalse(data['faster'])
        offer = data['options'][data['proposed']]
        self.assertEqual(offer, {'calories': 1750, 'protein': 140,
                                 'fat': 50, 'carbohydrate': 182})
        self.assertEqual(min(o['calories'] for o in data['options']), 1750)

    def test_on_pace_and_a_little_slower_is_quiet(self):
        self.days(weekly=0.3)
        self.assertEqual(self.get(), {'state': 'quiet'})

    def test_too_fast_gets_more_carbs(self):
        self.days(weekly=1.2)
        data = self.get()
        self.assertTrue(data['faster'])
        offer = data['options'][data['proposed']]
        self.assertEqual((offer['calories'], offer['fat']), (2250, 70))
        self.assertEqual(offer['carbohydrate'], 262)

    def test_gaining_slowly_gets_more(self):
        self.project.target_weight = 90
        self.project.save()
        self.days(weekly=0.3)
        data = self.get()
        offer = data['options'][data['proposed']] if 'options' in data else {}
        self.assertGreater(offer.get('calories', 0), 2000)

    def test_food_first(self):
        for eaten, skip in ((2300, ()), (1500, ()), (1950, range(1, 8))):
            with self.subTest(eaten=eaten, skip=skip):
                self.anna.food_diary.all().delete()
                self.days(eaten=eaten, skip=skip)
                self.assertEqual(self.get(), {'state': 'quiet'})

    def test_too_few_weighins(self):
        self.days()
        self.anna.food_diary.filter(date__gt=day(6)).update(weight_actual=0)
        self.assertEqual(self.get(), {'state': 'quiet'})

    def test_health_age_and_pregnancy_keep_it_to_the_coach(self):
        self.days()
        for extra in ({'health': ['Диабет / инсулинорезистентность']},
                      {'eating_disorder': 'Было раньше'}, {'age': '17'},
                      {'health_details': 'Кормлю грудью'}):
            with self.subTest(**extra):
                Questionnaire.objects.all().delete()
                self.answers(**extra)
                self.assertEqual(self.get(), {'state': 'quiet'})
        Questionnaire.objects.all().delete()
        self.answers()
        self.assertEqual(self.get()['state'], 'offer')

    def test_never_below_rest(self):
        self.project.target_calories = 1500
        self.project.save()
        self.days(eaten=1500)
        self.answers()  # burns about 1 500 at rest
        self.assertEqual(self.get(), {'state': 'quiet'})

    def test_water_of_the_cycle(self):
        self.days()
        entry = PeriodEntry.objects.create(user=self.anna, date=day(20))
        self.assertEqual(self.get(), {'state': 'quiet'})
        entry.date = day(8)
        entry.save()
        self.assertEqual(self.get()['state'], 'offer')

    def test_applied_from_tomorrow(self):
        self.days()
        self.assertEqual(self.post(action='apply', calories=1).status_code,
                         400)
        data = self.post(action='apply', calories=1750).json()
        self.assertEqual(data['state'], 'pending')
        self.assertEqual(self.post(action='apply', calories=1750).status_code,
                         400)
        calories.apply_due()
        self.project.refresh_from_db()
        self.assertEqual(self.project.target_calories, 2000)
        PlanChange.objects.update(starts_on=self.today)
        self.assertEqual(self.get(), {'state': 'quiet'})
        self.project.refresh_from_db()
        self.assertEqual(self.project.target_calories, 1750)
        self.assertEqual(self.project.target_fat, 50)
        # A day before it keeps its own norm, today has the new one.
        self.assertEqual(targets_of(
            self.anna, self.today - timedelta(1))['calories_target'], 2000)
        self.assertEqual(targets_of(self.anna, self.today)[
            'calories_target'], 1750)
        # The next one in two weeks.
        PlanChange.objects.update(starts_on=self.today - timedelta(14))
        self.anna.food_diary.update(calories_actual=1700)
        self.assertEqual(self.get()['state'], 'offer')

    def test_cancel_and_later(self):
        self.days()
        self.post(action='apply', calories=1750)
        self.assertEqual(self.post(action='cancel').json()['state'], 'offer')
        self.assertEqual(self.post(action='later').json(),
                         {'state': 'quiet'})
        PlanChange.objects.update(starts_on=self.today)
        self.assertEqual(self.get()['state'], 'offer')

    def test_numbers_typed_by_hand(self):
        self.days()
        self.post(action='apply', calories=1750)
        self.client.patch(f'/api/project/{self.project.pk}/',
                          {'target_calories': 1900}, format='json')
        self.assertEqual(self.get(), {'state': 'quiet'})
        row = PlanChange.objects.get()
        self.assertEqual((row.calories, row.old_calories, row.by_hand),
                         (1900, 2000, True))
        self.client.force_authenticate(self.anna)
        self.assertIsNone(
            self.client.get('/api/calories/mine/').json()['change'])

    def test_the_client_reads_it_once(self):
        self.days()
        self.post(action='apply', calories=1750)
        self.client.force_authenticate(self.anna)
        url = '/api/calories/mine/'
        self.assertEqual(self.client.get(url).json()['change']['calories'],
                         1750)
        self.client.post(url)
        self.assertIsNone(self.client.get(url).json()['change'])
        self.assertEqual(self.client.get('/api/calories/anna/').status_code,
                         403)

    def test_only_the_plans_coach(self):
        self.client.force_authenticate(self.wolf)
        self.assertEqual(self.client.get('/api/calories/anna/').status_code,
                         403)

    def test_attention_says_it_instead_of_the_stall(self):
        self.days()
        rows = self.client.get('/api/coach/attention/').json()
        kinds = [r['kind'] for r in rows[0]['reasons']]
        self.assertIn('calories', kinds)
        self.assertNotIn('stall', kinds)
