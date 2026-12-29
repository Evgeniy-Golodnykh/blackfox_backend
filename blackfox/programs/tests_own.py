from datetime import date
from unittest import mock

from rest_framework.test import APITestCase

from programs.models import OwnWorkout
from programs.tests import User, make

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

    def test_retry_and_stale(self):
        a = self.add(operation='abc', minutes=40)
        b = self.add(operation='abc', minutes=40)
        self.assertEqual(a.data['id'], b.data['id'])
        self.assertEqual(self.add(operation='abc', minutes=41).status_code,
                         409)
        self.assertEqual(OwnWorkout.objects.count(), 1)
        path = URL + str(a.data['id']) + '/'
        with today():
            for n, code in [(44, 200), (45, 409)]:
                res = self.client.patch(path, dict(
                    minutes=n, version=a.data['version']), format='json')
                self.assertEqual(res.status_code, code)

    def test_add_and_list(self):
        answer = self.add(minutes=40, result='8 км')
        self.assertEqual(answer.status_code, 201)
        self.assertEqual(answer.data['label'], 'Бег')
        self.add(kind='strength', title='Ноги в зале', done_on='2026-12-16')
        with today():
            rows = self.client.get(URL).data
        # The newest first; a title wins over the kind.
        self.assertEqual([r['label'] for r in rows], ['Ноги в зале', 'Бег'])

    def test_strength_sets(self):
        row = dict(name='Жим', key='0-0', plan='', unit='повт',
                   sets=[dict(kg=52.5, value=8, rpe=7)],
                   thread='row1', question='')
        self.assertEqual(self.add(kind='strength', exercises=[row])
                         .data['exercises'], [row])

    def test_range(self):
        self.add(done_on='2026-10-01')
        self.add(done_on='2026-12-01')
        with today():
            rows = self.client.get(URL, {'from': '2026-11-01',
                                         'to': '2026-12-31'}).data
            bad = self.client.get(URL, {'from': 'вчера'})
        self.assertEqual([r['done_on'] for r in rows], ['2026-12-01'])
        self.assertEqual(bad.status_code, 400)

    def test_planned_is_marked_done_on_its_day(self):
        self.assertTrue(self.add().data['done'])
        planned = self.add(done_on='2026-12-16').data
        self.assertFalse(planned['done'])
        url = f'{URL}{planned["id"]}/'
        with today():
            early = self.client.patch(url, {'done': True}, format='json')
        self.assertEqual(early.status_code, 400)
        with mock.patch('programs.own.local_today',
                        return_value=date(2026, 12, 16)):
            marked = self.client.patch(url, {'done': True}, format='json')
            # Moved ahead again — planned again.
            moved = self.client.patch(url, {'done_on': '2026-12-20'},
                                      format='json')
        self.assertTrue(marked.data['done'])
        self.assertFalse(moved.data['done'])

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

    def test_coach_sees_own_clients_only(self):
        from coaching.models import CoachClient

        self.add(minutes=30)
        coach = User.objects.create_user(
            username='coach', email='coach@example.com',
            password='Str0ng-pass-1', gender=User.Gender.MALE,
            role=User.Roles.COACH)
        self.client.force_authenticate(coach)
        with today():
            self.assertEqual(self.client.get(
                URL, {'user': 'anna'}).status_code, 403)
        CoachClient.objects.create(coach=coach, client=self.anna)
        with today():
            rows = self.client.get(URL, {'user': 'anna'}).data
            # Reading only: what the coach adds is their own.
            self.client.post(URL, {'done_on': '2026-12-14', 'kind': 'swim',
                                   'user': 'anna'}, format='json')
            again = self.client.get(URL, {'user': 'anna'}).data
        self.assertEqual([r['minutes'] for r in rows], [30])
        self.assertEqual(len(again), 1)
        # A client can't look at another client's.
        self.client.force_authenticate(make('boris'))
        with today():
            self.assertEqual([r['label'] for r in self.client.get(
                URL, {'user': 'anna'}).data], [])
