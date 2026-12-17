from datetime import date
from unittest import mock

from rest_framework.test import APITestCase

from programs.models import LiftMax
from programs.tests import User, make

URL = '/api/training/maxes/'


class LiftMaxTests(APITestCase):

    def setUp(self):
        self.anna = make('anna')
        self.client.force_authenticate(self.anna)

    def add(self, on=date(2026, 12, 17), **data):
        with mock.patch('programs.maxes.local_today', return_value=on):
            return self.client.post(URL, {
                'exercise': 'back_squat', 'name': 'Присед', 'weight': 100,
                'reps': 5, **data}, format='json')

    def test_history_the_newest_first(self):
        self.add(on=date(2026, 10, 1), weight=95)
        answer = self.add(weight='100.25')
        self.assertEqual(answer.status_code, 201)
        rows = self.client.get(URL).data
        self.assertEqual([float(r['weight']) for r in rows], [100.25, 95])
        self.assertEqual(rows[0]['done_on'], '2026-12-17')

    def test_the_same_day_replaces(self):
        self.add()
        self.assertEqual(self.add(weight=105).status_code, 200)
        self.assertEqual(LiftMax.objects.get().weight, 105)

    def test_limits(self):
        for bad in ({'weight': 0}, {'weight': 601}, {'reps': 0},
                    {'reps': 16}, {'name': ''}, {'exercise': ''}):
            with self.subTest(bad):
                self.assertEqual(self.add(**bad).status_code, 400)

    def test_only_ones_own(self):
        pk = self.add().data['id']
        self.client.force_authenticate(make('boris'))
        self.assertEqual(self.client.get(URL, {'user': 'anna'}).data, [])
        self.assertEqual(
            self.client.delete(f'{URL}{pk}/').status_code, 404)
        self.client.force_authenticate(self.anna)
        self.assertEqual(
            self.client.delete(f'{URL}{pk}/').status_code, 204)

    def test_a_stranger_coach_is_refused(self):
        self.add()
        coach = make('coach')
        coach.role = User.Roles.COACH
        coach.save()
        self.client.force_authenticate(coach)
        with mock.patch('coaching.access.can_view', return_value=False):
            refused = self.client.get(URL, {'user': self.anna.username})
        self.assertEqual(refused.status_code, 403)
        with mock.patch('coaching.access.can_view', return_value=True):
            seen = self.client.get(URL, {'user': self.anna.username})
        self.assertEqual(len(seen.data), 1)

    def test_signed_out(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(URL).status_code, 401)
