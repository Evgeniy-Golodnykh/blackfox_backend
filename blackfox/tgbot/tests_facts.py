from datetime import date
from unittest import mock

from django.test import TestCase, override_settings

from tgbot.facts import FACTS


@override_settings(TELEGRAM_REPORT_CARDS=False)
@mock.patch('tgbot.scheduler.time.sleep')
@mock.patch('tgbot.scheduler.refresh_diary')
@mock.patch('tgbot.scheduler.send_message')
class FactTests(TestCase):
    """Tuesday and Friday at 13:00: the next fact, in order."""

    TUESDAY, WEDNESDAY, FRIDAY = (date(2026, 12, 8), date(2026, 12, 9),
                                  date(2026, 12, 11))

    def setUp(self):
        from tgbot.models import TelegramAccount
        from tgbot.tests_notifications import make_client

        self.user = make_client('anna')
        TelegramAccount.objects.create(user=self.user, telegram_id=888)

    def facts(self, send):
        return [c for c in send.call_args_list if c.args[1].startswith('💡')]

    def run_at(self, day, time):
        from tgbot import scheduler
        from tgbot.tests_notifications import moscow
        scheduler.run(moscow(day, time), refresh=False)

    def test_twice_a_week_one_after_another(self, send, *_):
        from tgbot.telegram_api import SENT

        send.return_value = SENT
        self.run_at(self.TUESDAY, '12:50')
        self.assertFalse(self.facts(send))
        self.run_at(self.TUESDAY, '13:05')
        self.run_at(self.TUESDAY, '13:20')
        self.run_at(self.WEDNESDAY, '13:05')
        self.assertEqual(len(self.facts(send)), 1)
        self.run_at(self.FRIDAY, '13:05')
        first, second = self.facts(send)
        self.assertIn(FACTS[0][0], first.args[1])
        self.assertIn(FACTS[1][0], second.args[1])
        self.assertTrue(first.kwargs['html'])
        self.assertEqual(first.kwargs['markup']['inline_keyboard'][0][0][
            'url'], FACTS[0][2])

    def test_off_with_its_switch(self, send, *_):
        from tgbot.models import NotificationSettings
        from tgbot.telegram_api import SENT

        send.return_value = SENT
        NotificationSettings.objects.create(user=self.user, facts=False)
        self.run_at(self.TUESDAY, '13:05')
        self.assertFalse(self.facts(send))

    def test_fifty_short_facts(self, *_):
        self.assertEqual(len(FACTS), 50)
        for title, text, link in FACTS:
            self.assertLess(len(title) + len(text), 300)
            if link:
                self.assertTrue(link.startswith('https://fizikl.org/blog/'))
