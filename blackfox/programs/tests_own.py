from datetime import date
from unittest import mock

from rest_framework.test import APITestCase

from programs.models import OwnWorkout
from programs.tests import make

TODAY = date(2026, 12, 14)
URL = '/api/training/own/'


def today():
    return mock.patch('programs.own.local_today', return_value=TODAY)


class OwnWorkoutTests(APITestCase):

    def setUp(self):
        self.anna = make('anna')
        self.client.force_authenticate(self.anna)

    def add(self, **data):
        with today():
            return self.client.post(URL, {
                'done_on': '2026-12-13', 'kind': 'run', **data},
                format='json')

    def test_add_and_list(self):
        answer = self.add(minutes=40, result='8 км')
        self.assertEqual(answer.status_code, 201)
        self.assertEqual(answer.data['label'], 'Бег')
        self.add(kind='strength', title='Ноги в зале', done_on='2026-12-16')
        with today():
            rows = self.client.get(URL).data
        # The newest first; a title wins over the kind.
        self.assertEqual([r['label'] for r in rows], ['Ноги в зале', 'Бег'])

    def test_range(self):
        self.add(done_on='2026-10-01')
        self.add(done_on='2026-12-01')
        with today():
            rows = self.client.get(URL, {'from': '2026-11-01',
                                         'to': '2026-12-31'}).data
            bad = self.client.get(URL, {'from': 'вчера'})
        self.assertEqual([r['done_on'] for r in rows], ['2026-12-01'])
        self.assertEqual(bad.status_code, 400)

    def test_dates_within_a_year(self):
        self.assertEqual(self.add(done_on='2028-01-01').status_code, 400)
        self.assertEqual(self.add(kind='dance').status_code, 400)

    def test_change_and_delete_only_ones_own(self):
        pk = self.add().data['id']
        with today():
            changed = self.client.patch(f'{URL}{pk}/', {'feel': 4},
                                        format='json')
        self.assertEqual(changed.data['feel'], 4)
        self.client.force_authenticate(make('boris'))
        with today():
            self.assertEqual(self.client.get(URL).data, [])
            self.assertEqual(self.client.patch(
                f'{URL}{pk}/', {'feel': 1}, format='json').status_code, 404)
            self.assertEqual(
                self.client.delete(f'{URL}{pk}/').status_code, 404)
        self.client.force_authenticate(self.anna)
        self.assertEqual(self.client.delete(f'{URL}{pk}/').status_code, 204)
        self.assertFalse(OwnWorkout.objects.exists())

    def test_needs_sign_in(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(URL).status_code, 401)
