from rest_framework.test import APITestCase

from programs.tests import make
from programs.tests_personal import coach


class TemplateTests(APITestCase):
    def test_coach_isolation(self):
        url = '/api/coach/templates/'
        owner = coach('first')
        other = coach('second')
        data = {'title': 'Пресс', 'kind': 'block', 'body': '• Dead Bug 3×8',
                'owner': other.pk}
        self.client.force_authenticate(owner)
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 201)
        target = url + str(response.json()['id']) + '/'
        self.assertEqual(self.client.post(url, data).status_code, 400)
        self.client.force_authenticate(other)
        self.assertEqual(self.client.get(url).json(), [])
        self.assertEqual(self.client.delete(target).status_code, 404)
        self.client.force_authenticate(make('trainee'))
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_authenticate(owner)
        self.assertEqual(self.client.get(url).json()[0]['body'], data['body'])
        self.assertEqual(self.client.delete(target).status_code, 204)
