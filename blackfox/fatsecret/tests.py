import datetime as dt
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from fatsecret.tools import get_fooddiary_objects
from training.models import FoodDiary, Project

User = get_user_model()
TODAY = dt.date.today()


def fake_fatsecret(calories):
    """FatSecret's answer: `calories` for every day asked, no weights."""

    def answer(session, params, date):
        if params['method'] == 'weights.get_month.v2':
            return {'month': {}}
        return {'food_entry': [{'calories': calories}]}
    return answer


class DiaryCase(TestCase):
    """Ten stored days of 1000 kcal."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='anna', email='anna@example.com', password='Str0ng-1',
            gender='female', role='user', first_name='Anna')
        coach = User.objects.create_user(
            username='fox', email='fox@example.com', password='Str0ng-1',
            gender='male', role='coach', first_name='Fox')
        Project.objects.create(
            user=self.user, coach=coach,
            start_date=TODAY - dt.timedelta(days=30), start_weight=80,
            target_calories=1900, target_protein=150, target_fat=60,
            target_carbohydrate=190, target_fiber=25, target_sugar=40,
            target_weight=75)
        for days_ago in range(10):  # stored: 1000 kcal a day
            FoodDiary.objects.create(
                user=self.user, date=TODAY - dt.timedelta(days=days_ago),
                calories_actual=1000)

    def calories(self, days_ago):
        return FoodDiary.objects.get(
            user=self.user,
            date=TODAY - dt.timedelta(days=days_ago)).calories_actual


class RecheckTests(DiaryCase):
    """Food added in FatSecret to a day already stored."""

    def pull(self, **kwargs):
        fake = mock.patch('fatsecret.tools.get_fatsecret_data',
                          side_effect=fake_fatsecret(1800))
        with mock.patch('fatsecret.tools.fatsecret.get_session'), fake:
            FoodDiary.objects.bulk_create(
                get_fooddiary_objects(self.user, **kwargs))

    def test_by_default_only_the_latest_day(self):
        self.pull()
        self.assertEqual(self.calories(0), 1800)
        self.assertEqual(self.calories(1), 1000)

    def test_recheck_pulls_the_last_days_again(self):
        self.pull(recheck_days=7)
        self.assertEqual([self.calories(d) for d in range(7)], [1800] * 7)
        self.assertEqual(self.calories(7), 1000)
        self.assertEqual(FoodDiary.objects.filter(user=self.user).count(),
                         10)


class LoneDishTests(DiaryCase):
    """A day with one dish comes as the dish itself, not as a list."""

    def session(self):
        session = mock.Mock()

        def response(url, params, timeout=None):
            if params['method'] == 'weights.get_month.v2':
                return mock.Mock(json=lambda: {'month': {}})
            data = {
                'food_entries': {'food_entry': {
                    'food_entry_name': 'Суп', 'calories': '300'}}}
            return mock.Mock(json=lambda: data)

        session.get.side_effect = response
        return mock.patch('fatsecret.tools.fatsecret.get_session',
                          return_value=session)

    def test_it_is_pulled(self):
        with self.session():
            FoodDiary.objects.bulk_create(get_fooddiary_objects(self.user))
        self.assertEqual(self.calories(0), 300)

    def test_the_app_gets_a_list(self):
        self.user.fatsecret_token = self.user.fatsecret_secret = 't'
        self.user.save()
        client = APIClient()
        client.force_authenticate(self.user)
        with self.session():
            day = client.get('/api/fatsecret/foods_daily/',
                             {'date': TODAY.isoformat()}).json()
        self.assertEqual(day['food_entries']['food_entry'][0][
            'food_entry_name'], 'Суп')
