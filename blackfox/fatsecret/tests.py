import datetime as dt
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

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


class RecheckTests(TestCase):
    """Food added in FatSecret to a day already stored."""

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

    def pull(self, **kwargs):
        fake = mock.patch('fatsecret.tools.get_fatsecret_data',
                          side_effect=fake_fatsecret(1800))
        with mock.patch('fatsecret.tools.fatsecret.get_session'), fake:
            FoodDiary.objects.bulk_create(
                get_fooddiary_objects(self.user, **kwargs))

    def calories(self, days_ago):
        return FoodDiary.objects.get(
            user=self.user,
            date=TODAY - dt.timedelta(days=days_ago)).calories_actual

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
