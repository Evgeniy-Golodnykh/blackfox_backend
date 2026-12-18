from datetime import date

from django.test import TestCase
from rest_framework.test import APIClient

from users.models import MilestoneEvent, User


class FactsTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username='anna', email='anna@example.com', password='x',
            gender='female')
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def test_facts_and_events(self):
        from checkins.models import DailyCheckin

        DailyCheckin.objects.create(user=self.user, date=date(2026, 12, 1),
                                    sleep=5, wellbeing=3, stress=3,
                                    hunger=3)
        for key in ('water', 'water', 'protein'):
            self.assertEqual(self.api.post(
                '/api/milestones/event/', {'kind': 'tip', 'key': key},
                format='json').status_code, 204)
        self.assertEqual(self.api.post(
            '/api/milestones/event/', {'kind': 'share', 'key': 'x'},
            format='json').status_code, 400)
        data = self.api.get('/api/milestones/facts/').json()
        self.assertEqual(data['checkins'],
                         [{'date': '2026-12-01', 'good_sleep': True}])
        self.assertEqual(len(data['tips']), 2)
        self.assertEqual(data['videos'], [])
        self.assertIsNone(data['telegram'])
        self.assertIsNone(data['course_done'])
        self.assertEqual(MilestoneEvent.objects.count(), 2)

    def test_needs_sign_in(self):
        self.assertEqual(APIClient().get('/api/milestones/facts/')
                         .status_code, 401)
