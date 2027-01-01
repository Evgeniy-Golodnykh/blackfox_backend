from rest_framework.test import APIClient, APITestCase

from programs.models import ProgramAuthor, ProgramDay, TrainingProgram
from tgbot.tests import make_user

ROOT = '/api/coach/drafts/'
URL = ROOT + 'one/'
DAY = '/api/admin/programs/draft-demo/days/1/?draft_key=one&rev='


class DraftTests(APITestCase):
    def setUp(self):
        self.coach = make_user('writer', role='coach')
        self.client.force_authenticate(self.coach)
        self.body = dict(revision=0, data=dict(
            kind='day', title='New', count=1, plan={'title': 'New'},
            original=dict(day=1, title='Old', base='Run', easy='', hard='',
                          effort=None, minutes=None)))
        response = self.client.put(URL, self.body, format='json')
        self.assertEqual(response.status_code, 201, response.content)

    def test_isolation(self):
        self.client.force_authenticate(make_user('other', role='coach'))
        self.assertEqual(self.client.get(ROOT).json(), [])
        self.assertEqual(self.client.get(URL).status_code, 404)
        self.assertEqual(self.client.delete(URL + '?revision=1').status_code,
                         409)
        self.client.force_authenticate(make_user('client'))
        self.assertEqual(self.client.get(URL).status_code, 403)
        self.assertEqual(self.client.put(
            URL, self.body, format='json').status_code, 403)

    def test_second_device_and_delete(self):
        second = APIClient()
        second.force_authenticate(self.coach)
        self.assertEqual(second.get(URL).json()['data'], self.body['data'])
        self.body['revision'] = 1
        self.body['data']['title'] = 'Next'
        self.assertEqual(second.put(
            URL, self.body, format='json').json()['revision'], 2)
        self.body['data']['title'] = 'Stale'
        self.assertEqual(self.client.put(
            URL, self.body, format='json').status_code, 409)
        self.assertEqual(second.delete(URL + '?revision=2').status_code, 204)
        self.assertEqual(self.client.put(
            URL, self.body, format='json').status_code, 409)

    def test_publish_once(self):
        program = TrainingProgram.objects.create(
            slug='draft-demo', title='Demo', is_published=True)
        ProgramAuthor.objects.create(program=program, user=self.coach)
        row = ProgramDay.objects.create(
            program=program, day=1, title='Old', base='Run')
        self.assertEqual(self.client.put(
            DAY + '2', {'title': 'New'}).status_code, 409)
        self.assertEqual(self.client.put(
            DAY + '1', {'title': ''}).status_code, 400)
        row.refresh_from_db()
        self.assertEqual(row.title, 'Old')
        row.title = 'Changed'
        row.save()
        self.assertEqual(self.client.put(
            DAY + '1', {'title': 'New'}).status_code, 409)
        row.title = 'Old'
        row.save()
        response = self.client.put(DAY + '1', {'title': 'New'})
        self.assertEqual(response.status_code, 200, response.content)
        row.refresh_from_db()
        self.assertEqual(row.title, 'New')
        self.assertEqual(self.client.get(ROOT).json(), [])
        self.assertEqual(self.client.put(
            DAY + '1', {'title': 'Again'}).status_code, 409)

    def test_retry_publication(self):
        program = TrainingProgram.objects.create(
            slug='draft-demo', title='Demo', is_published=True)
        ProgramAuthor.objects.create(program=program, user=self.coach)
        row = ProgramDay.objects.create(
            program=program, day=1, title='Old', base='Run')
        url = DAY + '1&replay=1'
        for _ in range(2):
            response = self.client.put(url, {'title': 'New'})
            self.assertEqual(response.status_code, 200, response.content)
        row.refresh_from_db()
        self.assertEqual(row.title, 'New')
        self.assertEqual(self.client.put(
            URL, self.body, format='json').status_code, 409)
