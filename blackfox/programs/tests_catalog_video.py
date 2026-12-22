from rest_framework.test import APITestCase

from programs.tests import make
from programs.tests_personal import coach


class CatalogTests(APITestCase):
    url = '/api/coach/exercises/catalog/back-squat/'
    new = 'https://youtu.be/12345678901'

    def setUp(self):
        self.trainer = coach('trainer')
        self.admin = make('boss')
        self.admin.role = self.admin.Roles.ADMIN
        self.admin.save()
        self.client.force_authenticate(self.trainer)
        self.old = self.row()['video']

    def row(self):
        return next(x for x in self.rows() if x.get('key') == 'back-squat')

    def rows(self):
        return self.client.get('/api/coach/exercises/?catalog=1').data

    def send(self, action, **extra):
        payload = dict(action=action, previous=self.old, **extra)
        return self.client.post(self.url, payload, format='json').status_code

    def test_scope(self):
        self.assertEqual(self.send('global', video=self.new), 403)
        bad = self.send('personal', video='javascript:alert(1)')
        self.assertEqual(bad, 400)
        self.assertEqual(self.send('personal', video=self.new), 204)
        self.assertEqual(self.send('personal', video=self.new), 204)
        self.assertEqual(len([x for x in self.rows() if not x.get('key')]), 1)
        self.assertEqual(self.row()['video'], self.old)
        self.client.force_authenticate(self.admin)
        self.assertFalse(any(not x.get('key') for x in self.rows()))
        self.client.force_authenticate(make('user'))
        self.assertEqual(self.send('report', reason='wrong'), 403)

    def test_reports(self):
        self.assertEqual(self.send('report', reason=' '), 400)
        for reason in ('bad', 'wrong'):
            self.assertEqual(self.send('report', reason=reason), 204)
        self.assertNotIn('reports', self.row())
        self.client.force_authenticate(self.admin)
        reports = self.row()['reports']
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]['reason'], 'wrong')
        self.assertEqual(self.send('global', video=self.new), 204)
        self.assertNotIn('reports', self.row())
        self.assertEqual(self.send('global', video=self.old), 409)
        self.client.force_authenticate(self.trainer)
        self.assertEqual(self.row()['video'], self.new)

    def test_dismiss(self):
        self.assertEqual(self.send('report', reason='test'), 204)
        self.client.force_authenticate(self.admin)
        pk = self.row()['reports'][0]['id']
        self.assertEqual(self.send('dismiss', report=pk), 204)
        self.assertNotIn('reports', self.row())
        self.assertEqual(self.row()['video'], self.old)
