import json
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APITestCase

from aicoach import coach, context, portions
from aicoach.providers import ProviderError
from aicoach.tests import diary, make_user
from training.models import FoodDiary


@override_settings(AI_PROVIDER='fake', AI_BETA_USERS='')
class PortionTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user('test_portion')
        self.client.force_authenticate(self.user)
        for n in range(1, 5):
            day = coach.today_of(self.user) - timedelta(days=n)
            diary(self.user, day)
            if n <= 2:
                FoodDiary.objects.filter(date=day).update(calories_actual=1950)
        self.option = dict(name='Хлеб', grams=72, next=50, saved=55,
                           meal='Dinner', over=2, normal=0)

    def ask(self):
        return self.client.post('/api/ai/food-hint/',
                                {'options': [self.option]}, format='json')

    @patch('aicoach.coach.complete')
    def test_cache_and_privacy(self, call):
        choice = dict(index=0, idea='Отложите хлеб к ужину.',
                      why='Этот вариант чаще встречался вечером.')
        call.return_value = json.dumps(choice)
        self.assertEqual(self.ask().data, choice)
        self.assertEqual(self.ask().data, choice)
        self.assertEqual(call.call_count, 1)
        content = call.call_args.args[3][0]['content']
        self.assertNotIn(self.user.username, content)
        self.assertEqual(len(json.loads(content)['days']), 4)
        self.option['name'] = 'Другой продукт'
        self.assertEqual(self.ask().data, {})
        self.assertEqual(call.call_count, 1)

    @patch('aicoach.coach.complete')
    def test_diary_disabled(self, call):
        prefs = context.prefs_of(self.user)
        prefs.use_diary = False
        prefs.save()
        self.assertEqual(self.ask().data, {})
        call.assert_not_called()

    @patch('aicoach.coach.complete', side_effect=ProviderError('timeout'))
    def test_error(self, call):
        self.assertEqual(self.ask().data, {})
        self.assertEqual(self.ask().data, {})
        self.assertEqual(call.call_count, 1)

    def test_limits(self):
        for index in [None, True, -1, 1, '0']:
            self.assertFalse(portions.checked(dict(
                index=index, idea='пример', why='пример'), 1))
        self.assertFalse(portions.checked(dict(
            index=0, idea='Убрать 500 г', why='пример'), 1))
        self.option['grams'] = -10
        self.assertEqual(self.ask().status_code, 400)

    def test_food_hint_without_calorie_goal(self):
        day = coach.today_of(self.user)
        diary(self.user, day)
        today = FoodDiary.objects.filter(user=self.user, date=day)
        for target in (None, 0):
            with self.subTest(target=target):
                today.update(calories_target=target, protein_target=None)
                response = self.client.get('/api/ai/food-hint/')
                self.assertEqual(response.status_code, 200)
                self.assertIsNone(response.data['hint'])
                self.assertEqual(response.data['options'], [])
                today.update(protein_target=120)
                hint = self.client.get('/api/ai/food-hint/').data['hint']
                self.assertEqual(hint['kind'], 'protein')
                self.assertEqual(hint['sub'], 'За день 1 690 ккал')
