from datetime import timedelta
from unittest.mock import patch

from django.test import override_settings
from django.utils.timezone import now
from rest_framework.test import APITestCase

from checkins.models import DailyCheckin, WhoopNight
from coaching.models import CoachClient
from programs.models import WhoopLink
from programs.tests import make
from programs.tests_personal import coach
from programs.whoop import WhoopError, cipher
from tgbot.models import NotificationSettings

URL = '/api/integrations/whoop/nights/'


@override_settings(WHOOP_CLIENT_ID='demo', WHOOP_CLIENT_SECRET='demo')
class NightTests(APITestCase):
    def setUp(self):
        self.user = make('anna')
        self.client.force_authenticate(self.user)
        WhoopLink.objects.create(
            user=self.user, member=42, expires=now() + timedelta(days=1),
            tokens=cipher().encrypt(b'["access","refresh"]').decode())
        self.wake = (now() - timedelta(days=2)).replace(hour=23, minute=0)
        self.sleep = dict(
            id='abc', user_id=42, end=self.wake.isoformat(), nap=False,
            score_state='SCORED', score=dict(stage_summary=dict(
                total_light_sleep_time_milli=240 * 60000,
                total_slow_wave_sleep_time_milli=90 * 60000,
                total_rem_sleep_time_milli=120 * 60000,
                total_awake_time_milli=555555)))
        self.recovery = dict(
            sleep_id='abc', user_id=42, score_state='SCORED',
            score=dict(hrv_rmssd_milli=62.7, resting_heart_rate=54,
                       recovery_score=80))
        m = patch('programs.whoop.remote')
        self.remote = m.start()
        self.addCleanup(m.stop)

    def sync(self):
        self.remote.side_effect = [
            dict(records=[self.recovery]),
            dict(records=[self.sleep, dict(self.sleep, nap=True, id='nap')])]
        return self.client.post(URL)

    def test_timezone_and_replay(self):
        NotificationSettings.objects.create(user=self.user,
                                            timezone='Europe/Moscow')
        date = self.wake.date() + timedelta(days=1)
        DailyCheckin.objects.create(user=self.user, date=date, sleep=2,
                                    wellbeing=3, hunger=1, stress=2)
        self.sync()
        data = self.sync().json()
        self.assertEqual(len(data['days']), 1)
        self.assertEqual(data['days'][0], dict(
            date=date.isoformat(), minutes=450, recovery=80,
            hrv=62.7, resting=54,
            details=dict(light=240, deep=90, rem=120, awake=9)))
        self.assertEqual(WhoopNight.objects.count(), 1)
        self.assertEqual(DailyCheckin.objects.get().sleep, 2)
        self.assertIn('/v2/activity/sleep?', self.remote.call_args.args[1])
        self.assertIn('/v2/recovery?', self.remote.call_args_list[0].args[1])

    def test_delayed_recovery(self):
        self.recovery['score_state'] = 'PENDING_SCORE'
        self.assertIsNone(self.sync().json()['days'][0]['hrv'])
        self.recovery['score_state'] = 'SCORED'
        self.assertEqual(self.sync().json()['days'][0]['hrv'], 62.7)
        self.assertFalse(DailyCheckin.objects.exists())

    def test_missing(self):
        self.recovery['score']['user_calibrating'] = True
        self.sleep['score'] = {}
        row = self.sync().json()['days'][0]
        self.assertIsNone(row['minutes'])
        self.assertIsNone(row['recovery'])

    def test_access(self):
        self.sync()
        viewer = coach('trainer')
        self.client.force_authenticate(viewer)
        self.assertEqual(self.client.get(URL + '?user=anna').status_code, 403)
        CoachClient.objects.create(coach=viewer, client=self.user)
        data = self.client.get(URL + '?user=anna').json()
        self.assertEqual(len(data['days']), 1)
        self.assertFalse(data['connected'])
        self.assertEqual(self.client.post(URL).status_code, 403)

    def test_wrong_owner(self):
        self.sleep['user_id'] = 999
        self.assertEqual(self.sync().status_code, 502)
        self.assertFalse(WhoopNight.objects.exists())

    def test_failed_page(self):
        self.sync()
        self.remote.side_effect = [
            dict(records=[]), dict(records=[self.sleep], next_token='next'),
            WhoopError('unavailable')]
        self.assertEqual(self.client.post(URL).status_code, 502)
        self.assertEqual(WhoopNight.objects.get().minutes, 450)

    def test_disconnected(self):
        WhoopLink.objects.all().delete()
        self.assertEqual(self.client.post(URL).status_code, 403)
        self.remote.assert_not_called()

    def test_need_and_score_are_distinct(self):
        self.sleep['score'].update(
            sleep_performance_percentage=70, sleep_needed=dict(
                baseline_milli=453 * 60000,
                need_from_sleep_debt_milli=127 * 60000,
                need_from_recent_strain_milli=48 * 60000,
                need_from_recent_nap_milli=-30 * 60000))
        details = self.sync().json()['days'][0]['details']
        self.assertEqual(details['needed'], 598)
        self.assertEqual(details['performance'], 70)

    def test_explicit_history_and_regular_refresh(self):
        older = dict(self.sleep, id='old',
                     end=(now() - timedelta(days=175)).isoformat())
        self.remote.side_effect = [dict(records=[]), dict(records=[older])]
        data = self.client.post(URL + '?history=1').json()
        self.assertEqual(len(data['days']), 1)
        self.assertEqual(len(self.sync().json()['days']), 2)
        self.assertEqual(WhoopNight.objects.count(), 2)

    def test_checkin_and_whoop_are_independent(self):
        day = self.sync().json()['days'][0]
        payload = dict(date=day['date'], sleep=2, wellbeing=1, stress=4,
                       hunger=3, weight=81.5)
        for status, sleep in [(201, 2), (200, 3)]:
            payload['sleep'] = sleep
            response = self.client.post('/api/checkins/', payload,
                                        format='json')
            self.assertEqual(response.status_code, status, response.content)
            self.assertEqual(self.client.get(URL).json()['days'], [day])
        self.recovery['score']['recovery_score'] = 95
        self.assertEqual(self.sync().json()['days'][0]['recovery'], 95)
        self.assertEqual(DailyCheckin.objects.values(*payload).get(),
                         dict(payload, date=DailyCheckin.objects.get().date))

    def test_selective_health(self):
        self.sleep['score']['respiratory_rate'] = 15.8
        self.recovery['score'].update(spo2_percentage=98.1,
                                      skin_temp_celsius=33.2)
        details = self.sync().json()['days'][0]['details']
        self.assertEqual(details['temperature'], 33.2)
        self.assertEqual(details['spo2'], 98.1)
        self.assertEqual(details['breathing'], 15.8)
        disabled = dict.fromkeys(['spo2', 'temperature', 'hrv',
                                  'resting', 'recovery', 'sleep'], 'off')
        self.client.post('/api/integrations/sources/', disabled,
                         format='json')
        self.remote.reset_mock()
        self.remote.side_effect = [dict(records=[self.sleep])]
        day = self.client.post(URL).json()['days'][0]
        self.assertEqual(self.remote.call_count, 1)
        self.assertIsNone(day['minutes'])
        self.assertIsNone(day['hrv'])
        self.assertEqual(day['details'], {'breathing': 15.8})
        self.assertEqual(WhoopNight.objects.get().details, details)
