from rest_framework.test import APITestCase

from coaching.models import CoachClient, DayComment
from coaching.tests import User, make
from coaching.tests_attention import day, food, plan
from coaching import tests_panel

URL = '/api/coach/summary/'


class SummaryTests(APITestCase):
    """«Сводка»: the coach's own clients, whole and by part."""

    personal_for = tests_panel.PanelTests.personal_for

    def setUp(self):
        self.fox = make('fox', User.Roles.COACH)
        self.wolf = make('wolf', User.Roles.COACH)

    def get(self, viewer, days=30):
        self.client.force_authenticate(viewer)
        response = self.client.get(URL, {'days': days})
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_partial_diary(self):
        from training.models import FoodDiary
        client = make('partial')
        plan(client, self.fox)
        food(client, 1)
        entries = FoodDiary.objects.filter(user=client)
        entries.update(fat_actual=None, protein_actual=140)
        self.assertEqual(self.get(self.fox)['food']['exact'], 0)
        entries.update(protein_actual=None)
        self.assertEqual(self.get(self.fox)['food']['protein'], 0)

    def test_parts_pulse_and_attention(self):
        anna = make('anna', fatsecret_token='t', fatsecret_secret='s')
        plan(anna, self.fox, start=80, target=70)
        food(anna, 1)
        food(anna, 2)
        olga = make('olga')
        CoachClient.objects.create(client=olga, coach=self.fox)
        ivan = make('ivan')
        plan(ivan, self.wolf)
        petr = make('petr')
        self.personal_for(petr, 3)
        DayComment.objects.create(client=anna, coach=self.fox, date=day(1),
                                  text='Хорошо')

        data = self.get(self.fox)
        counts = data['counts']
        self.assertEqual(counts['total'], 3)          # not Wolf's Ivan
        self.assertEqual(counts['food'], 2)
        self.assertEqual(counts['food_planned'], 1)
        self.assertEqual(counts['food_waiting'], 1)
        self.assertEqual(counts['training_only'], 1)
        self.assertEqual(counts['personal'], 1)
        self.assertEqual(counts['fatsecret'], 1)
        self.assertEqual(data['pulse']['food'],
                         {'percent': 100, 'previous': 0, 'active': 1,
                          'of': 1})
        self.assertEqual(data['pulse']['training']['of'], 1)
        self.assertEqual(data['food']['food_days'], 2.0)
        self.assertEqual(len(data['weeks']), 12)
        self.assertEqual(data['weeks'][-1]['food'] + data['weeks'][-2]['food']
                         >= 1, True)
        self.assertEqual(data['replies']['total'], 1)
        self.assertEqual(data['replies']['clients'], 1)
        self.assertEqual([p['title'] for p in data['programs']],
                         ['Личные программы'])
        names = {a['username'] for a in data['attention']}
        self.assertNotIn('ivan', names)

    def test_coach_only_and_periods(self):
        anna = make('anna')
        self.client.force_authenticate(anna)
        self.assertEqual(self.client.get(URL).status_code, 403)
        self.assertEqual(self.get(self.fox, 7)['period_days'], 7)
        self.assertEqual(self.get(self.fox, 'x')['period_days'], 30)
        self.assertEqual(self.get(self.fox, 45)['period_days'], 30)
