from django.test import TestCase
from rest_framework.test import APITestCase

from coaching.models import CoachClient
from coaching.tests import User, make
from coaching.tests_attention import food, plan
from questionnaire.models import Questionnaire
from training.goals import GAIN, KEEP, LOSE, goal_of, initial
from training.models import Project


class InitialGoalTests(TestCase):

    def test_answer_first_unless_the_weights_disagree(self):
        self.assertEqual(initial('Набрать мышечную массу', 70, 70), GAIN)
        self.assertEqual(initial('Набрать мышечную массу', 70, 75), GAIN)
        self.assertEqual(initial('Снизить вес', 70, 75), GAIN)
        self.assertEqual(initial('Поддерживать форму', 70, 70), KEEP)
        self.assertEqual(initial(None, 84, 75), LOSE)
        self.assertEqual(initial('Наладить питание и самочувствие', 84, 84),
                         KEEP)


class GoalSignalsTests(APITestCase):

    def setUp(self):
        self.fox = make('fox', User.Roles.COACH)

    def kinds(self):
        self.client.force_authenticate(self.fox)
        rows = self.client.get('/api/coach/attention/').json()
        return {r['username']: [x['kind'] for x in r['reasons']]
                for r in rows}

    def linked(self, name):
        user = make(name)
        user.fatsecret_token, user.fatsecret_secret = 't', 's'
        user.save()
        return user

    def test_gaining_too_fast_and_keeping_is_quiet(self):
        gleb = self.linked('gleb')
        p = plan(gleb, self.fox, start=70, target=70)
        p.goal = GAIN
        p.save()
        for back in range(0, 21):
            food(gleb, back, weight=70 + (21 - back) * 0.1)  # +0,7 kg a week
        nina = self.linked('nina')
        p = plan(nina, self.fox, start=60, target=60)
        p.goal = KEEP
        p.save()
        for back in range(0, 21):
            food(nina, back, weight=60.0)
        kinds = self.kinds()
        self.assertIn('fast_gain', kinds['gleb'])
        self.assertNotIn('nina', kinds)

    def test_a_plan_without_a_goal_takes_the_questionnaire(self):
        kate = make('kate')
        Questionnaire.objects.create(
            version=1, answers={'goal': 'Набрать мышечную массу'},
            consent_at='2026-12-01T10:00:00Z', user=kate)
        CoachClient.objects.create(coach=self.fox, client=kate)
        self.client.force_authenticate(self.fox)
        response = self.client.post('/api/project/', {
            'user': 'kate', 'coach': 'fox', 'start_date': '2026-12-10',
            'start_weight': 60, 'target_weight': 60, 'target_calories': 2400,
            'target_carbohydrate': 300, 'target_fat': 70,
            'target_fiber': 25, 'target_protein': 130, 'target_sugar': 50,
        })
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['goal'], GAIN)
        self.assertEqual(goal_of(Project.objects.get(user=kate)), GAIN)
