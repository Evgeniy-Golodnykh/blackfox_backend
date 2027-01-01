from rest_framework.test import APITestCase

from programs.models import ProgramDay, TrainingProgram, WorkoutLog
from programs.tests import make, on


class SyncTests(APITestCase):
    url = '/api/programs/hyrox/days/1/'

    def setUp(self):
        program = TrainingProgram.objects.get(slug='hyrox')
        program.is_published = True
        program.save()
        self.day = ProgramDay.objects.create(
            program=program, day=1, title='A', base='Run')
        self.user = make('writer24')
        self.client.force_authenticate(self.user)
        patch = on(1)
        patch.start()
        self.addCleanup(patch.stop)
        self.client.post('/api/programs/hyrox/start/')
        self.plan = self.client.get(self.url).json()['plan_version']

    def write(self, minutes='47', rev=0, suffix=''):
        data = dict(rows=[], planVersion=self.plan, minutes=minutes)
        return self.client.put(self.url + 'draft/' + suffix,
                               dict(data=data, revision=rev), format='json')

    def test_private(self):
        self.assertEqual(self.write(suffix='?owner=0').status_code, 403)
        self.assertEqual(self.write().status_code, 200)
        self.assertFalse(WorkoutLog.objects.exists())
        self.client.force_authenticate(make('someone24'))
        self.client.post('/api/programs/hyrox/start/')
        self.assertIsNone(self.client.get(self.url).json()['draft']['data'])

    def test_sync(self):
        self.assertEqual(self.write().json()['revision'], 1)
        self.assertEqual(self.write().json()['revision'], 1)
        current = self.client.get(self.url).json()['draft']
        self.assertEqual(current['data']['minutes'], '47')
        self.assertEqual(self.write('35').status_code, 409)
        self.assertEqual(self.write('35', 1).status_code, 200)
        payload = dict(actual_minutes=35, version=None, plan_version=self.plan)
        save = self.url + '?draft_rev='
        self.assertEqual(self.client.put(
            save + '1', payload, format='json').status_code, 409)
        for _ in range(2):
            res = self.client.put(save + '2', payload, format='json')
            self.assertEqual(res.status_code, 200, res.content)
            self.assertIsNone(res.json()['draft']['data'])
        self.assertEqual(WorkoutLog.objects.count(), 1)
        self.assertEqual(self.write('47', 2).status_code, 409)

    def test_changed(self):
        self.day.base = 'Rest'
        self.day.save()
        self.assertEqual(self.write().status_code, 409)

    def test_discard_and_late_autosave(self):
        self.assertEqual(self.write().status_code, 200)
        url = self.url + 'draft/?revision='
        self.assertEqual(self.client.delete(url + '0').status_code, 409)
        self.assertEqual(self.client.delete(url + '1').status_code, 204)
        self.assertEqual(self.write('42', 1).status_code, 409)
        self.assertIsNone(self.client.get(self.url).json()['draft']['data'])

    def test_result_cannot_cross_profiles(self):
        self.write()
        res = self.client.put(self.url + '?owner=0', {'actual_minutes': 12})
        self.assertEqual(res.status_code, 403)
        self.assertFalse(WorkoutLog.objects.exists())
        self.assertIsNotNone(
            self.client.get(self.url).json()['draft']['data'])
