from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from tgbot import scheduler
from tgbot.models import NotificationLog, NotificationSettings, TelegramAccount
from tgbot.telegram_api import BLOCKED, SENT
from tgbot.tests_notifications import (
    TEST_URL, TG_ID, TODAY, User, eat, make_client, moscow,
)


class AuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_client()
        cls.coach = User.objects.get(role='coach')
        for user in (cls.user, cls.coach):
            TelegramAccount.objects.create(user=user, telegram_id=TG_ID)

    def test_stop(self):
        scheduler.set_all_notifications(TG_ID, False)
        with patch.object(scheduler, 'morning_workout') as workout:
            self.assertEqual(scheduler.run(moscow(TODAY, '08:00'), True), [])
            workout.assert_not_called()

    @patch('tgbot.scheduler.send_message', return_value=BLOCKED)
    def test_shared_block(self, send):
        msg = scheduler.digest.checkin_reminder(self.user, TODAY)
        scheduler.run_for(self.user, moscow(TODAY, '08:10'), False, False,
                          None, due=lambda *_: [(msg, TODAY)] * 2)
        send.assert_called_once()
        self.assertFalse(TelegramAccount.objects.filter(can_write=True))
        self.assertEqual(NotificationSettings.objects.filter(
            weekly_report=False).count(), 2)

    @patch('tgbot.scheduler.refresh_diary')
    def test_dry(self, refresh):
        eat(self.user, TODAY)
        self.assertTrue(scheduler.run(moscow(TODAY, '21:01'), True))
        refresh.assert_not_called()
        self.assertFalse(NotificationLog.objects.exists())

    def test_roles(self):
        api = APIClient()
        for user, kind in [(self.user, 'coach_week'), (self.coach, 'checkin')]:
            api.force_authenticate(user)
            self.assertEqual(api.post(TEST_URL, {'kind': kind}).status_code,
                             403)

    @patch('tgbot.scheduler.send_message', return_value=SENT)
    @patch('tgbot.scheduler.card_data', side_effect=ValueError)
    def test_picture_fallback(self, data, send):
        eat(self.user, TODAY)
        msg = scheduler.digest.daily_report(self.user, TODAY)
        with self.assertLogs('tgbot.scheduler', 'ERROR'):
            result = scheduler.deliver(
                self.user.telegram, msg, TODAY, object())
        self.assertEqual(result, SENT)
        send.assert_called_once()
        self.assertEqual(scheduler.deliver(self.user.telegram, msg, TODAY),
                         'skipped')

    @patch('tgbot.telegram_api.send_message')
    def test_gap_waits_for_acceptance(self, send):
        from programs.personal import send_in_background
        from tgbot.telegram_api import FAILED

        send.side_effect = [FAILED, SENT]
        for accepted in [False, True]:
            self.assertEqual(send_in_background(
                self.coach, 'Тест', None, wait=True), accepted)

    def test_inactive(self):
        from programs.bot import tell_client

        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertFalse(tell_client(self.user, 'Тест', '/stats'))
        self.assertFalse(scheduler.recipients().filter(pk=self.user.pk))

    def test_local_clock(self):
        for zone, day, hour in [
                ('America/New_York', '2026-03-08', '12:00'),
                ('America/New_York', '2026-11-01', '13:00'),
                ('Asia/Kathmandu', '2026-11-01', '02:15'),
                ('invalid', '2026-11-01', '05:00')]:
            now = scheduler.as_local(day + ' ' + hour, 'UTC')
            local = scheduler.local_now_for(
                NotificationSettings(timezone=zone), now)
            self.assertEqual(local.strftime('%H:%M'), '08:00')
