from datetime import date, timedelta
from unittest.mock import patch

from django.test import override_settings
from rest_framework.test import APITestCase

from aicoach import context, nutrition_review
from aicoach.tests import diary, make_user
from training.models import FoodDiary

TODAY = date(2026, 12, 21)


@override_settings(AI_PROVIDER='fake', AI_BETA_USERS='')
class NutritionTests(APITestCase):
    def setUp(self):
        self.user = make_user('review')
        self.client.force_authenticate(self.user)

    def summary(self, diary=True, careful=False):
        return nutrition_review.prompt(
            self.user, TODAY, dict(diary=diary, careful=careful))

    def test_windows(self):
        for offset in (0, 1, 7, 8, 14, 15):
            diary(self.user, TODAY - timedelta(days=offset))
        diary(make_user('other'), TODAY - timedelta(days=2))
        text = self.summary()
        self.assertEqual(text.count('записей 2/7'), 2)
        self.assertIn('2026-12-14 — 2026-12-20', text)
        self.assertIn('Белок, г: среднее 68', text)
        self.assertIn('Клетчатка, г: среднее 20', text)

    def test_partial_targets(self):
        for i, (actual, target) in enumerate(
                [(900, 1000), (2200, 2000), (1111, 1000),
                 (900, None), (800, 0), (0, 1000)], 1):
            FoodDiary.objects.create(
                user=self.user, date=TODAY - timedelta(days=i),
                calories_actual=actual, calories_target=target)
        text = self.summary()
        self.assertIn('записей 5/7', text)
        self.assertIn('±10%: 2/3', text)
        self.assertNotIn('Белок, г:', text)

    def test_missing(self):
        self.assertEqual(self.summary().count('записей 0/7'), 2)
        FoodDiary.objects.create(user=self.user, date=TODAY - timedelta(1),
                                 calories_actual=1234)
        self.assertIn('Нет цели.', self.summary())

    def test_privacy(self):
        with self.assertNumQueries(0):
            self.assertFalse(self.summary(diary=False))
            self.assertFalse(self.summary(careful=True))

    @patch('aicoach.coach.complete', return_value='{"text":"OK"}')
    def test_api(self, call):
        for ask in ('Разбери моё питание за неделю', 'Разбери мою динамику'):
            response = self.client.post('/api/ai/messages/', {'text': ask})
            self.assertEqual(response.status_code, 201)
            self.assertIn(nutrition_review.GUIDE, call.call_args.args[2])
        prefs = context.prefs_of(self.user)
        prefs.use_diary = False
        prefs.save()
        self.client.post('/api/ai/messages/', {'text': 'Оцени рацион'})
        self.assertNotIn(nutrition_review.GUIDE, call.call_args.args[2])
