from datetime import timedelta
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from aicoach import coach, context, facts
from aicoach.models import AiMessage, AiPlan
from aicoach.tests import diary, make_user
from programs.models import DeviceSession, OwnWorkout, WhoopLink


@override_settings(AI_PROVIDER='fake', AI_TRAINING=True, AI_BETA_USERS='')
class ContextTests(APITestCase):
    def setUp(self):
        self.user = make_user('fox_context')
        self.client.force_authenticate(self.user)
        self.today = coach.today_of(self.user)
        self.prefs = context.prefs_of(self.user)

    def toggle(self, **kw):
        result = self.client.patch('/api/ai/memory/', kw, format='json')
        self.assertEqual(result.status_code, 200)
        self.prefs.refresh_from_db()

    @patch('aicoach.coach.complete', return_value='{"todo":["test"]}')
    def test_revision_and_plan(self, call):
        coach.plan(self.user)
        coach.plan(self.user)
        call.assert_called_once()
        diary(self.user, self.today)
        coach.plan(self.user)
        self.assertEqual(call.call_count, 2)
        AiMessage.objects.create(user=self.user, role='user', text='secret')
        self.toggle(use_diary=False)
        self.assertFalse(AiPlan.objects.exists())
        self.assertEqual(coach.history(self.user), [])
        coach.plan(self.user)
        self.assertNotIn('1690', call.call_args.args[2])
        self.assertFalse(call.call_args.args[4]['diary'])

    def test_selected_weight(self):
        with patch('tgbot.digest.weights_by_date', return_value={
                self.today - timedelta(days=i): 80 + i for i in range(3)}):
            label = facts.weight(self.user, self.today, 7)
        self.assertIn('77,0 кг', label)

    @patch('aicoach.coach.complete', return_value='{"text":"ok"}')
    def test_selected_day(self, call):
        day = self.today - timedelta(days=1)
        diary(self.user, day)
        res = self.client.post('/api/ai/messages/', dict(
            intent='day', start=day.isoformat(), text='Обзор'), format='json')
        self.assertEqual(res.status_code, 201)
        self.assertIn('1690', str(res.data['message']['sources']))
        self.assertEqual(call.call_args.args[4]['scenario'], 'day')

    @patch('aicoach.coach.complete')
    def test_preview_and_validation(self, call):
        self.client.get('/api/ai/?preview=1')
        res = self.client.post('/api/ai/messages/', dict(
            intent='dynamics', period=8, text='Вес'), format='json')
        self.assertEqual(res.status_code, 400)
        call.assert_not_called()

    def test_sources(self):
        link = WhoopLink.objects.create(user=self.user, member=42)
        now = timezone.now()
        own = OwnWorkout.objects.create(user=self.user, done=True,
                                        done_on=self.today, minutes=30)
        for i, source in enumerate(('whoop', 'whoop', 'garmin')):
            DeviceSession.objects.create(
                user=self.user, own=own, started=now, source=source,
                ended=now + timedelta(minutes=30), external_id=str(i),
                reviewed_at=now, metrics=dict(avg_hr=140 + i, kcal=999))

        def rows():
            return facts.linked(self.user, self.today, self.today, self.prefs)

        self.assertEqual(rows(), [])
        self.toggle(use_devices=True)
        self.assertEqual(len(rows()), 1)
        self.assertIn('141', rows()[0])
        self.assertIn('999 ккал', rows()[0])
        DeviceSession.objects.update(own=None)
        self.assertEqual(rows(), [])
        DeviceSession.objects.update(own=own)
        link.delete()
        self.assertEqual(rows(), [])

    @patch('aicoach.coach.complete')
    def test_late_plan(self, call):
        def revoke(*args):
            self.toggle(use_programs=False)
            return '{}'
        call.side_effect = revoke
        with self.assertRaises(coach.providers.ProviderError):
            coach.plan(self.user)
        self.assertFalse(AiPlan.objects.exists())

    @patch('aicoach.coach.complete')
    def test_inflight_plan(self, call):
        def generate(*args):
            with self.assertRaises(coach.providers.ProviderError):
                coach.plan(self.user)
            return '{}'
        call.side_effect = generate
        coach.plan(self.user)
        call.assert_called_once()

    @patch('aicoach.coach.complete', return_value='{"text":"ok"}')
    def test_week_action(self, call):
        day = self.today - timedelta(days=self.today.weekday())
        result = self.client.post('/api/ai/messages/', dict(
            intent='week', start=str(day), scope='Свои', text='Итоги'),
            format='json')
        self.assertEqual(result.status_code, 201)
        self.assertEqual(call.call_args.args[4]['scenario'], 'week')
        self.assertIn(str(day), call.call_args.args[2])

    def test_energy_once(self):
        from activity.models import WhoopCycle
        from aicoach import dynamics
        now = timezone.now()
        day = self.today
        diary(self.user, day)
        self.toggle(use_devices=True)
        WhoopLink.objects.create(user=self.user, member=42)
        WhoopCycle.objects.create(user=self.user, member=42, cycle=1,
                                  start=now, date=day, partial=False,
                                  kcal=2309)
        for i in range(2):
            own = OwnWorkout.objects.create(user=self.user, done=True,
                                            done_on=day, minutes=28)
            DeviceSession.objects.create(
                user=self.user, own=own, started=now, source='whoop',
                ended=now + timedelta(minutes=28), external_id=str(i),
                reviewed_at=now, metrics=dict(kcal=247, distance_m=3200,
                                              z0=25, z1=1311, z2=342, z5=0))
        rows = facts.linked(self.user, day, day, self.prefs)
        self.assertEqual(len(rows), 2)
        for value in ('247 ккал', '3200 м', 'Z1 21:51', 'Z5 0:00'):
            self.assertIn(value, rows[0])
        self.assertNotIn('Z4', rows[0])
        _, _, eaten, burned, _ = dynamics.gather(self.user, day)
        total = dynamics.energy_total(eaten, burned, day, day)
        self.assertEqual(total['burned'], 2309)
        self.assertEqual(total['balance'], 1690 - 2309)
        self.assertIn('247 ккал', context.build(self.user, day)['text'])
