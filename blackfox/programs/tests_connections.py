from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from programs.models import OwnWorkout
from programs.tests import make


@override_settings(CACHES={"default": {
    "BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class ConnectionTests(TestCase):
    url = '/api/users/me/devices/'

    def setUp(self):
        cache.clear()
        self.api = APIClient()
        self.user = make('runner')
        self.api.force_authenticate(self.user)

    def send(self, action, source='whoop'):
        return self.api.post(self.url, dict(action=action, source=source),
                             format='json')

    def test_disabled(self):
        self.assertFalse(self.api.get(self.url).data['enabled'])
        self.assertEqual(self.send('connect').status_code, 403)

    @override_settings(DEVICE_DEMO=True)
    def test_roles(self):
        self.send('connect')
        self.api.force_authenticate(make('other'))
        self.assertFalse(self.api.get(self.url).data['devices'])
        for role in ['coach', 'admin']:
            self.user.role = role
            self.user.save()
            self.api.force_authenticate(self.user)
            self.assertEqual(self.api.get(self.url).status_code, 403)
            self.assertEqual(self.send('connect').status_code, 403)

    @override_settings(DEVICE_DEMO=True)
    def test_merge(self):
        self.assertEqual(self.send('connect', 'invalid').status_code, 400)
        self.send('connect')
        self.send('expire')
        self.assertEqual(self.send('sync').status_code, 400)
        self.send('connect')
        self.assertTrue(self.send('connect', 'garmin').data['review'])
        self.assertEqual(self.send('primary', 'garmin').data['primary'],
                         'garmin')
        self.assertFalse(self.send('one', 'garmin').data['review'])
        self.assertFalse(self.send('sync').data['review'])
        self.send('disconnect', 'garmin')
        self.assertEqual(OwnWorkout.objects.count(), 1)

    @override_settings(DEVICE_DEMO=True)
    def test_separate(self):
        self.send('connect', 'garmin')
        self.send('connect')
        self.assertFalse(self.send('both').data['review'])
        self.assertEqual(OwnWorkout.objects.count(), 2)
