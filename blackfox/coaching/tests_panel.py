from datetime import timedelta

from rest_framework.test import APITestCase

from coaching.panel import runway_reasons
from coaching.tests import User, make
from coaching.tests_attention import TODAY, day, food, plan
from training.models import FoodDiary

URL = '/api/clients/panel/'


class PanelTests(APITestCase):
    """One row a client, the same for a coach and the admin."""

    def setUp(self):
        self.fox = make('fox', User.Roles.COACH)
        self.wolf = make('wolf', User.Roles.COACH)

    def rows(self, viewer):
        self.client.force_authenticate(viewer)
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 200, response.content)
        return {r['username']: r for r in response.json()}

    def personal_for(self, client, days):
        """Fox's personal program for the client, started two days ago,
        with `days` workouts written."""

        self.client.force_authenticate(self.fox)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post('/api/coach/personal/', {
                'email': client.email, 'title': 'Сила',
                'starts_on': day(2).isoformat()}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        slug = response.json()['slug']
        for number in range(1, days + 1):
            self.client.post(f'/api/admin/programs/{slug}/days/', {
                'day': number, 'title': f'День {number}',
                'base': 'Присед 5×5'}, format='json')
        return slug

    def test_the_week_the_weight_the_food_and_the_goal(self):
        anna = make('anna', fatsecret_token='t', fatsecret_secret='s')
        plan(anna, self.fox, start=80, target=70)
        food(anna, 1, weight=78.0)
        FoodDiary.objects.filter(user=anna, date=day(1)).update(
            protein_actual=150)               # in the norm
        food(anna, 2, calories=2500)          # over
        food(anna, 9, weight=79.0)
        row = self.rows(self.fox)['anna']
        self.assertEqual(row['food']['week'],
                         ['none'] * 5 + ['off', 'norm'])
        self.assertEqual(row['food']['weight_week'], -1.0)
        self.assertEqual(row['food']['last_food'], day(1).isoformat())
        self.assertEqual(row['food']['source'], 'fatsecret')
        self.assertEqual(row['food']['goal'],
                         {'target': 70, 'left': 8.0, 'kind': 'lose'})
        self.assertIsNone(row['personal'])

    def test_food_typed_in_by_hand_and_none_at_all(self):
        ivan = make('ivan')
        plan(ivan, self.fox)
        food(ivan, 0)
        olga = make('olga')
        plan(olga, self.fox)
        rows = self.rows(self.fox)
        self.assertEqual(rows['ivan']['food']['source'], 'manual')
        self.assertIsNone(rows['olga']['food']['source'])
        self.assertIsNone(rows['olga']['food']['last_food'])

    def test_only_own_clients_for_a_coach_and_all_for_the_admin(self):
        anna, ivan = make('anna'), make('ivan')
        plan(anna, self.fox)
        plan(ivan, self.wolf)
        self.assertEqual(set(self.rows(self.fox)), {'anna'})
        admin = make('boss', User.Roles.ADMIN)
        rows = self.rows(admin)
        self.assertEqual(rows['ivan']['coach']['username'], 'wolf')
        self.assertEqual(rows['anna']['coach']['name'], 'Fox')

    def test_a_client_is_refused(self):
        self.client.force_authenticate(make('anna'))
        self.assertEqual(self.client.get(URL).status_code, 403)

    def test_a_client_only_trained_shows_no_food(self):
        anna = make('anna')
        plan(anna, self.wolf)  # wolf leads her food
        food(anna, 1)
        self.personal_for(anna, days=3)  # written till today
        row = self.rows(self.fox)['anna']
        self.assertIsNone(row['food'])
        self.assertEqual(row['personal']['until'],
                         TODAY.isoformat())
        self.assertEqual(len(row['personal']['week']), 7)
        self.assertEqual(row['reasons'][0]['kind'], 'runway')
        # Wolf still sees her food; her workouts aren't his.
        wolf_row = self.rows(self.wolf)['anna']
        self.assertIsNotNone(wolf_row['food'])
        self.assertIsNone(wolf_row['personal'])

    def test_how_far_it_is_written(self):
        def text(days):
            row = {'until': TODAY + timedelta(days=days)}
            found = runway_reasons(row, TODAY)
            return found[0]['text'] if found else None

        self.assertEqual(text(2), 'Расписано на 2 дня')
        self.assertEqual(text(1), 'Расписано на 1 день')
        self.assertEqual(text(0), 'Расписано до сегодня')
        self.assertEqual(text(-1), 'Тренировки кончились')
        self.assertIsNone(text(3))
        self.assertEqual(runway_reasons({'until': None}, TODAY)[0]['text'],
                         'Тренировки не расписаны')

    def test_skip_and_unreported_are_different(self):
        from coaching.panel import personal_of
        from programs.models import PersonalProgram

        user = make('alex')
        slug = self.personal_for(user, days=3)
        personal = PersonalProgram.objects.get(program__slug=slug)
        days = list(personal.program.days.order_by('day'))
        for i, block in enumerate(days):
            block.reported_skip = i == 1
        monday = TODAY - timedelta(days=TODAY.weekday())
        rows = [(monday + timedelta(days=i), block, None)
                for i, block in enumerate(days)]
        week = personal_of(personal, rows, [], monday + timedelta(days=2))
        self.assertEqual(week['week'][:3], ['unreported', 'missed', 'ahead'])
