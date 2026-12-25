from datetime import timedelta
from unittest.mock import patch

from rest_framework.test import APITestCase

from coaching.models import CoachClient
from programs.models import OwnWorkout
from programs.tests import START, make
from programs.tests_personal import coach

URL = '/api/training/recovery/'


@patch('programs.recovery.local_today', return_value=START)
class RecoveryTests(APITestCase):
    def setUp(self):
        self.user = make('runner')
        self.trainer = coach('trainer')
        CoachClient.objects.create(client=self.user, coach=self.trainer)
        self.url = URL + '?user=' + self.user.username
        self.data = dict(start=str(START), phase='deload', weeks=2)

    def test_access(self, clock):
        self.client.force_authenticate(coach('outsider'))
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.put(
            self.url, self.data, format='json').status_code, 403)
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.put(
            URL, self.data, format='json').status_code, 403)

    def test_schedule(self, clock):
        self.client.force_authenticate(self.trainer)
        res = self.client.put(self.url, self.data, format='json')
        self.assertEqual(len(res.json()['schedule']), 2)
        invalid = dict(self.data, start=str(START + timedelta(days=1)))
        self.assertEqual(self.client.put(
            self.url, invalid, format='json').status_code, 400)
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.get(URL).json()['schedule'],
                         res.json()['schedule'])
        self.client.force_authenticate(self.trainer)
        self.data['phase'] = None
        cleared = self.client.put(self.url, self.data, format='json')
        self.assertEqual(cleared.json()['schedule'], {})

    def test_missing_and_planned(self, clock):
        self.client.force_authenticate(self.user)
        for done, effort in [(True, 5), (True, None), (False, 7)]:
            OwnWorkout.objects.create(
                user=self.user, done_on=START, done=done, title='Run',
                minutes=30, effort=effort, kind='run')
        days = self.client.get(URL).json()['days']
        self.assertEqual(days[-1], dict(date=str(START), count=2,
                                        measured=1, load=150))
        self.assertIsNone(days[-2]['load'])

    def test_readiness(self, clock):
        from programs.readiness import readiness

        days = [dict(count=1, measured=0), {}]
        self.assertIsNone(readiness(days, None))
        days[-1].update(sleep=2, wellbeing=2, stress=2, hunger=1)
        facts = readiness(days, None)
        self.assertEqual(facts['level'], 'easy')
        self.assertIsNone(facts['load'])
        days[-1].update(sleep=5, wellbeing=4)
        self.assertEqual(readiness(days, None)['level'], 'usual')

    def test_fox(self, clock):
        from checkins.models import DailyCheckin

        DailyCheckin.objects.create(user=self.user, date=START, sleep=2,
                                    wellbeing=2, stress=2, hunger=1)
        self.client.force_authenticate(self.trainer)
        with self.settings(AI_READINESS=False):
            self.assertEqual(self.client.post(self.url).status_code, 403)
        raw = '{"condition":"Если устали","action":"3×6","reason":"Сон"}'
        with self.settings(AI_PROVIDER='fake', AI_TRAINING=False,
                           AI_READINESS=True,
                           AI_BETA_USERS=''), patch(
                'programs.readiness.coach.complete', return_value=raw) as ai:
            self.assertTrue(self.client.get(self.url).json()['fox'])
            ai.assert_not_called()
            trainer = self.client.post(self.url).json()
            self.client.force_authenticate(self.user)
            client = self.client.post(URL).json()
            for key in ('condition', 'action', 'reason'):
                self.assertEqual(client[key], trainer[key])
            self.assertNotEqual(client['cue'], trainer['cue'])
            self.assertEqual(ai.call_count, 1)
            DailyCheckin.objects.filter(user=self.user).update(sleep=4)
            self.assertEqual(self.client.post(URL).status_code, 200)
            self.assertEqual(ai.call_count, 2)
            self.client.force_authenticate(coach('outside'))
            self.assertEqual(self.client.post(self.url).status_code, 403)

    def test_shared_retry(self, clock):
        from programs.readiness import shared, Unavailable

        raw = '{"condition":"Если устали","action":"3×6","reason":"Сон"}'
        with patch('programs.readiness.coach.complete',
                   side_effect=['bad', raw, raw, raw]) as ai:
            with self.assertRaises(Unavailable):
                shared(self.user, START, 1, {})
            shared(self.user, START, 1, {})
            shared(self.user, START, 1, {})
            shared(self.user, START, 2, {})
            shared(make('other'), START, 1, {})
            self.assertEqual(ai.call_count, 4)

    def test_context(self, clock):
        from programs.readiness_context import matching, week

        days = [dict(count=1, measured=0, calories_actual=100),
                dict(count=0, measured=0, calories_actual=1800,
                     calories_target=2000, sleep=4, wellbeing=3)]
        summary = week(days)
        self.assertEqual(summary['calories']['actual'], 1800)
        self.assertEqual(summary['checkins'], 1)
        self.assertIsNone(summary['load'])
        plan = dict(title='Ноги', text='Приседания со штангой 4×8')
        aliases = {'приседания со штангой': 'Присед', 'bsq': 'Присед'}
        sets = [dict(value=8, kg=50)]
        logs = [(START, [dict(name='BSq', sets=sets, unit='повт')])]
        self.assertEqual(matching(plan, logs, aliases)['Присед']['sets'],
                         sets)
        self.assertEqual(matching(plan, [], aliases), {})
