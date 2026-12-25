from datetime import date

from django.test import TestCase

from activity.models import ActivityDay
from programs.devices import candidates, confirm, ingest
from programs.models import DeviceSession, OwnWorkout
from programs.tests import make
from tgbot.models import NotificationSettings

WHOOP = dict(id='w1', start='2025-01-02T23:30:00Z',
             end='2025-01-03T00:15:00Z', sport_name='running',
             score_state='SCORED', score={'kilojoule': 418.4, 'strain': 12})
GARMIN = dict(activityId=42, startTimeInSeconds=1735860600,
              durationInSeconds=2700, activityType='RUNNING',
              distanceInMeters=8100, activeKilocalories=460)


class ConnectTests(TestCase):
    def setUp(self):
        self.user = make('runner')
        self.other = make('other')

    def test_import(self):
        s, new = ingest(self.user, 'whoop', WHOOP)
        self.assertTrue(new)
        self.assertAlmostEqual(s.metrics['kcal'], 100)
        self.assertFalse(OwnWorkout.objects.exists())
        entry = confirm(self.user, s.pk, separate=True).own
        self.assertEqual(entry.done_on, date(2025, 1, 3))
        self.assertEqual(entry.minutes, 45)
        self.assertTrue(entry.done)
        self.assertIsNone(entry.effort)
        self.assertFalse(ActivityDay.objects.exists())
        self.assertEqual(confirm(self.user, s.pk).own, entry)
        self.assertEqual(OwnWorkout.objects.count(), 1)

    def test_replay(self):
        s, _ = ingest(self.user, 'whoop', dict(WHOOP, score_state='PENDING'))
        self.assertEqual(s.metrics, {})
        s2, new = ingest(self.user, 'whoop', WHOOP)
        self.assertFalse(new)
        self.assertEqual(s.pk, s2.pk)
        self.assertEqual(s2.metrics['strain'], 12)
        confirm(self.user, s.pk, separate=True).own.delete()
        ingest(self.user, 'whoop', WHOOP)
        self.assertIsNone(confirm(self.user, s.pk, separate=True).own)

    def test_two_devices(self):
        s, _ = ingest(self.user, 'garmin', GARMIN)
        w, _ = ingest(self.user, 'whoop', WHOOP)
        self.assertEqual(candidates(w)['devices'].get(), s)
        with self.assertRaises(ValueError):
            confirm(self.user, w.pk, separate=True)
        a = confirm(self.user, s.pk, separate=True, reviewed_ids={
            'own': [], 'logs': [], 'devices': [w.pk]})
        b = confirm(self.user, w.pk, own_id=a.own.pk)
        self.assertEqual(a.own, b.own)
        self.assertEqual(a.own.kind, 'run')
        self.assertEqual(OwnWorkout.objects.count(), 1)
        self.assertEqual(s.metrics['distance_m'], 8100)

    def test_local_day_and_manual(self):
        NotificationSettings.objects.create(
            user=self.user, timezone='America/New_York')
        entry = OwnWorkout.objects.create(user=self.user, done=True,
                                          done_on=date(2025, 1, 2),
                                          minutes=49, effort=7)
        w, _ = ingest(self.user, 'whoop', WHOOP)
        self.assertEqual(confirm(self.user, w.pk, own_id=entry.pk).own, entry)
        entry.refresh_from_db()
        self.assertEqual((entry.minutes, entry.effort), (49, 7))

    def test_isolation(self):
        w, _ = ingest(self.user, 'whoop', WHOOP)
        with self.assertRaises(DeviceSession.DoesNotExist):
            confirm(self.other, w.pk, separate=True)
        self.other.role = 'coach'
        self.other.save()
        with self.assertRaises(type(self.user).DoesNotExist):
            ingest(self.other, 'garmin', GARMIN)

    def test_invalid(self):
        for row in [dict(WHOOP, end=WHOOP['start']),
                    dict(WHOOP, start='2025-01-02T23:30:00'),
                    dict(WHOOP, score={'kilojoule': -1})]:
            with self.assertRaises(ValueError):
                ingest(self.user, 'whoop', row)
        self.assertFalse(DeviceSession.objects.exists())
