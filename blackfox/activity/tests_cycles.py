from datetime import timedelta
from unittest.mock import patch

from django.test import override_settings
from django.utils.timezone import now
from rest_framework.test import APITestCase

from activity.cycles import burned
from activity.models import ActivityDay, WhoopCycle
from course.progress import local_today
from programs.models import WhoopLink
from programs.tests import make

URL = '/api/integrations/whoop/cycles/'


@override_settings(WHOOP_CLIENT_ID='demo', WHOOP_CLIENT_SECRET='demo')
class CycleTests(APITestCase):
    def setUp(self):
        self.user = make('cycleuser')
        self.client.force_authenticate(self.user)
        self.link = WhoopLink.objects.create(user=self.user, member=42)
        self.today = local_today(self.user)
        self.row = dict(user_id=42, id=1, score_state='SCORED',
                        start=now().isoformat(),
                        score=dict(kilojoule=8368, strain=12.4))
        ActivityDay.objects.create(user=self.user, date=self.today,
                                   calories_burned=1700)

    def sync(self):
        with patch('activity.cycles.pages',
                   return_value=[dict(records=[self.row])]):
            return self.client.post(URL)

    def test_priority_replay_and_disconnect(self):
        self.assertEqual(self.sync().status_code, 200)
        self.sync()
        self.assertEqual(WhoopCycle.objects.count(), 1)
        self.assertEqual(burned(self.user)[self.today], 2000)
        data = self.client.get('/api/activity/').json()['days'][0]
        self.assertEqual(data['strain'], 12.4)
        self.assertTrue(data['partial'])
        self.assertEqual(data['source'], 'whoop')
        self.link.delete()
        self.assertEqual(burned(self.user)[self.today], 1700)
        self.assertEqual(self.sync().status_code, 403)

    def test_stale_partial_and_missing(self):
        self.row['start'] = (now() - timedelta(days=1)).isoformat()
        self.sync()
        self.assertEqual(burned(self.user), {self.today: 1700})
        self.row['start'] = now().isoformat()
        self.row['score']['kilojoule'] = None
        self.sync()
        self.assertEqual(burned(self.user), {self.today: 1700})

    def test_foreign(self):
        self.row['user_id'] = 9999
        self.assertEqual(self.sync().status_code, 502)
        self.assertFalse(WhoopCycle.objects.exists())

    def test_completed_cycle_and_health_fallback_by_date(self):
        start = now() - timedelta(days=2)
        self.row.update(start=start.isoformat(),
                        end=(start + timedelta(days=1)).isoformat())
        self.sync()
        date = WhoopCycle.objects.get().date
        ActivityDay.objects.create(user=self.user, date=date,
                                   calories_burned=1920)
        self.assertEqual(burned(self.user), {date: 2000, self.today: 1700})

    def test_selective_sources(self):
        path = '/api/integrations/sources/'
        self.assertEqual(self.client.post(
            path, {'steps': 'garmin'}, format='json').status_code, 400)
        self.client.post(path, {'energy': 'off', 'strain': 'off'},
                         format='json')
        self.row['step_count'] = 2680
        self.sync()
        data = self.client.get('/api/activity/').json()['days'][0]
        self.assertEqual(data['steps'], 2680)
        self.assertIsNone(data['strain'])
        self.assertIsNone(WhoopCycle.objects.get().kcal)
        self.assertFalse(burned(self.user))
        self.client.post(path, {'steps': 'off'}, format='json')
        with patch('activity.cycles.pages') as pages:
            self.client.post(URL)
            pages.assert_not_called()

    def test_webhook(self):
        import base64
        import hmac
        import time

        path = '/api/integrations/whoop/webhook/'
        raw = b'{"user_id":42,"type":"sleep.updated"}'
        stamp = str(int(time.time() * 1000))
        digest = hmac.digest(b'demo', stamp.encode() + raw, 'sha256')
        self.assertEqual(self.client.post(path).status_code, 401)
        for _ in range(2):
            response = self.client.post(
                path, raw, content_type='application/json',
                HTTP_X_WHOOP_SIGNATURE_TIMESTAMP=stamp,
                HTTP_X_WHOOP_SIGNATURE=base64.b64encode(digest).decode())
            self.assertEqual(response.status_code, 204)
        data = self.client.get('/api/integrations/sources/').json()
        self.assertEqual(data['pending'], {'nights': True})

    def test_recent_request_and_incomplete_score(self):
        self.row.update(score_state='PENDING_SCORE', score=None,
                        step_count=304)
        with patch('programs.whoop.access_token', return_value='test'), (
                patch('programs.whoop.remote')) as remote:
            remote.return_value = dict(records=[self.row], next_token='x')
            self.assertEqual(self.client.post(URL).status_code, 200)
            remote.assert_called_once_with(
                'GET', '/developer/v2/cycle?limit=25', 'test')
        day = self.client.get('/api/activity/').json()['days'][0]
        self.assertEqual(day['steps'], 304)
        self.assertIsNone(day['strain'])

    def test_invalid_old_record_and_foreign_member(self):
        bad = dict(self.row, start='invalid')
        with patch('activity.cycles.pages',
                   return_value=[dict(records=[self.row, bad])]):
            self.assertEqual(self.client.post(URL).status_code, 200)
        self.assertEqual(WhoopCycle.objects.count(), 1)
        self.row['id'] = 5
        with patch('activity.cycles.pages', return_value=[dict(
                records=[self.row, dict(self.row, user_id=999)])]):
            self.assertEqual(self.client.post(URL).status_code, 502)
        self.assertEqual(WhoopCycle.objects.count(), 1)

    def test_signed_cycle_ids_are_opaque(self):
        for key in (-2147483648, '-2147483648', -(2**63), 2**63 - 1):
            self.row.update(id=key, step_count=14257)
            self.assertEqual(self.sync().status_code, 200)
        self.assertEqual(WhoopCycle.objects.count(), 3)
        day = self.client.get('/api/activity/').json()['days'][0]
        self.assertEqual(day['steps'], 14257)
        self.assertEqual(day['calories_burned'], 2000)

    def test_stale_page_retries_and_keeps_real_dates(self):
        old = dict(self.row, start=(now() - timedelta(days=11)).isoformat(),
                   end=(now() - timedelta(days=10)).isoformat())
        new = dict(self.row, id=-42, step_count=123)
        with patch('activity.cycles.pages', side_effect=[
                [dict(records=[old])], [dict(records=[new])]]) as pages:
            result = self.client.post(URL)
        self.assertEqual(pages.call_args.args[3], 8)
        self.assertEqual(result.json()['latest'], self.today.isoformat())
        self.assertEqual(WhoopCycle.objects.count(), 2)
        self.assertEqual(burned(self.user)[self.today], 2000)

    def test_stale_only_does_not_confirm_current_sync(self):
        self.row.update(start=(now() - timedelta(days=11)).isoformat(),
                        end=(now() - timedelta(days=10)).isoformat())
        self.sync()
        data = self.client.get('/api/integrations/sources/').json()
        self.assertNotIn('cycles', data['synced'])
        self.assertEqual(burned(self.user)[self.today], 1700)
