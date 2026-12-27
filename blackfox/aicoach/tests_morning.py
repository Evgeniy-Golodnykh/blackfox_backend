from datetime import timedelta
from unittest.mock import patch

from django.test import override_settings
from rest_framework.test import APITestCase

from aicoach import coach, context, morning
from aicoach.tests import make_user
from checkins.models import DailyCheckin, WhoopNight
from programs.models import WhoopLink

URL = '/api/ai/plan/?morning=1'


@override_settings(AI_PROVIDER='fake', AI_TRAINING=True, AI_BETA_USERS='')
class MorningTests(APITestCase):
    def setUp(self):
        self.user = make_user('fox_morning', first='Анна')
        self.client.force_authenticate(self.user)
        self.now = morning.local_now(self.user).replace(hour=8)
        clock = patch('aicoach.morning.local_now', return_value=self.now)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        model = patch('aicoach.coach.complete', return_value=(
            '{"morning":"Пробная сводка","todo":["Чек-ин"],"text":"OK"}'))
        self.model = model.start()
        self.addCleanup(model.stop)

    def test_hours(self):
        for hour in (4, 12, 23):
            self.clock.return_value = self.now.replace(hour=hour)
            self.assertEqual(self.client.get(URL).data, {})
        self.model.assert_not_called()
        self.clock.return_value = self.now.replace(hour=5)
        self.assertEqual(self.client.get(URL).data['name'], 'Анна')

    def test_late_sync(self):
        prefs = context.prefs_of(self.user)
        prefs.use_devices = True
        prefs.save()
        WhoopLink.objects.create(user=self.user, member=22)
        self.assertFalse(self.client.get(URL).data['metrics'])
        for i in range(8):
            WhoopNight.objects.create(
                user=self.user, sleep_id=str(i),
                wake=self.now - timedelta(days=i),
                minutes=370 if i else 340, hrv=150)
        card = self.client.get(URL).data
        self.assertEqual(card['metrics'][0]['value'], '5 ч 40 мин')
        self.assertIn('370.0', self.model.call_args.args[2])
        self.assertEqual(coach.plan(self.user)['morning'], card)
        self.assertEqual(self.model.call_count, 2)
        self.client.patch('/api/ai/memory/', {'use_devices': False},
                          format='json')
        self.assertFalse(self.client.get(URL).data['metrics'])
        self.assertNotIn('WHOOP', self.model.call_args.args[2])

    def test_checkin_discussion(self):
        DailyCheckin.objects.create(user=self.user, date=self.now.date(),
                                    sleep=3, stress=2, hunger=2, wellbeing=4)
        self.assertEqual(self.client.get(URL).data['metrics'][1]['value'],
                         '4/5')
        result = self.client.post('/api/ai/messages/', dict(
            intent='morning', text='Обсудим'), format='json')
        self.assertEqual(result.status_code, 201)
        self.assertIn('Пробная сводка', self.model.call_args.args[2])

    def test_partial_cycle_does_not_trigger_second_generation(self):
        from activity.models import WhoopCycle

        prefs = context.prefs_of(self.user)
        prefs.use_devices = True
        prefs.save()
        WhoopLink.objects.create(user=self.user, member=22)
        cycle = WhoopCycle.objects.create(
            user=self.user, member=22, cycle=1, start=self.now,
            date=self.now.date(), partial=True, kcal=230, strain=1)
        self.client.get(URL)
        cycle.kcal = 300
        cycle.strain = 2
        cycle.save()
        self.client.get(URL)
        self.model.assert_called_once()

    def test_no_invented_metrics(self):
        self.assertEqual(self.client.get(URL).data['metrics'], [])
        self.model.assert_called_once()
