from datetime import date
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from recap.tests_bot import ReadyMessageTests
from tgbot.models import NotificationLog, TelegramAccount


class Today(date):
    # 11 December: no year's recap for anna, so last month's.
    @classmethod
    def today(cls):
        return date(2026, 12, 11)


class PreviewTests(TestCase):

    setUp = ReadyMessageTests.setUp

    @mock.patch('recap.management.commands.recap_preview.send',
                return_value='sent')
    @mock.patch('recap.management.commands.recap_preview.send_message')
    def test_sends_to_admins_and_logs_nothing(self, note, send):
        admin = type(self.user).objects.create_user(
            'boss', 'boss@example.com', 'Str0ng-pass-1',
            gender=self.user.Gender.MALE, role=self.user.Roles.ADMIN)
        TelegramAccount.objects.create(user=admin, telegram_id=42)
        out = StringIO()
        with mock.patch('recap.stats.peers_streaks', return_value=[]):
            with mock.patch('recap.management.commands.recap_preview.date',
                            Today):
                call_command('recap_preview', stdout=out)
        self.assertIn('boss: sent', out.getvalue())
        self.assertEqual(note.call_args[0][0], 42)
        message = send.call_args[0][1]
        self.assertIn('итоги за ноябрь готовы', message.text)
        self.assertFalse(NotificationLog.objects.exists())

    @mock.patch('recap.management.commands.recap_preview.send',
                return_value='sent')
    @mock.patch('recap.management.commands.recap_preview.send_message')
    def test_sample_numbers_when_no_one_has_a_recap(self, note, send):
        admin = type(self.user).objects.create_user(
            'boss', 'boss@example.com', 'Str0ng-pass-1',
            gender=self.user.Gender.MALE, role=self.user.Roles.ADMIN)
        TelegramAccount.objects.create(user=admin, telegram_id=42)
        call_command('recap_preview', '--day', '2026-10-01',
                     stdout=StringIO())
        self.assertIn('примерные', note.call_args[0][1])
        message = send.call_args[0][1]
        self.assertIn('итоги за 2026 год готовы', message.text)
        self.assertEqual(message.share['variant'], 23)

    @mock.patch('recap.management.commands.recap_preview.send_photo',
                return_value='sent')
    @mock.patch('recap.management.commands.recap_preview.send_message')
    def test_the_admin_chat_when_no_admin_has_the_bot(self, note, photo):
        out = StringIO()
        chat = self.settings(TELEGRAM_NOTIFY_CHAT_ID='-100',
                             APP_BASE_URL='https://app.example')
        drawn = mock.patch('share.render.render', return_value=b'png')
        with chat, drawn:
            call_command('recap_preview', '--day', '2026-10-01', stdout=out)
        self.assertIn('admin chat: sent', out.getvalue())
        self.assertEqual(note.call_args[0][0], '-100')
        markup = photo.call_args[1]['markup']
        self.assertEqual(markup['inline_keyboard'][0][0]['url'],
                         'https://app.example/recap/year/2026-01-01')
