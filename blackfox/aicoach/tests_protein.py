import json
from unittest.mock import patch

from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APITestCase

from aicoach import coach, context, protein, providers
from aicoach.tests import diary, make_user
from training.models import FoodDiary


@override_settings(AI_PROVIDER='fake', AI_BETA_USERS='', AI_TRAINING=True)
class ProteinTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user('foxprotein')
        self.client.force_authenticate(self.user)
        diary(self.user, coach.today_of(self.user), protein=72)
        FoodDiary.objects.filter(user=self.user).update(calories_actual=1120)

    def ask(self):
        response = self.client.post('/api/ai/food-hint/',
                                    {'mode': 'protein'}, format='json')
        self.assertEqual(response.status_code, 200)
        return response.json()

    @patch('aicoach.context.workout_lines', return_value=['Бег'])
    @patch('aicoach.coach.complete')
    def test_choice(self, call, load):
        self.user.ai_memory.create(kind='food', text='Люблю птицу')
        call.return_value = '{"index":1,"why":"Вы любите птицу."}'
        result = self.ask()
        self.assertEqual(result['gap'], 48)
        self.assertEqual(result['grams'], 150)
        self.assertEqual(result['kcal'], 248)
        payload = json.loads(call.call_args.args[3][0]['content'])
        self.assertEqual(payload['training']['sessions'], ['Бег'])
        self.assertIn('Люблю птицу', str(payload))
        self.assertTrue(payload['period'])
        self.assertEqual(self.ask(), result)
        call.assert_called_once()

    @patch('aicoach.coach.complete')
    def test_privacy(self, call):
        prefs = context.prefs_of(self.user)
        prefs.use_diary = False
        prefs.save()
        self.assertEqual(self.ask(), {})
        call.assert_not_called()

    @patch('aicoach.coach.complete', side_effect=providers.ProviderError('x'))
    def test_failure(self, call):
        self.assertEqual(self.ask(), {})
        call.assert_called_once()

    @patch('aicoach.coach.complete')
    def test_no_training_or_survey(self, call):
        prefs = context.prefs_of(self.user)
        prefs.use_programs = prefs.use_questionnaire = False
        prefs.save()
        self.user.ai_memory.create(kind='food', text='Рис',
                                   source='questionnaire')
        call.return_value = '{"index":null}'
        self.assertTrue(self.ask()['skip'])
        payload = json.loads(call.call_args.args[3][0]['content'])
        self.assertEqual(payload['training'], {})
        self.assertEqual(payload['preferences'], [])

    def test_validation(self):
        self.assertEqual(protein.checked({'index': None}, []), {'skip': True})
        self.assertEqual(protein.checked({'index': 10}, []), {})
        self.assertFalse(protein.choices(48, 20))
