from datetime import date, datetime, timedelta
from unittest import mock

import pytz
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from programs.models import (
    ProgramDay, ProgramEnrollment, ProgramInfo, ProgramPrice,
    TrainingProgram,
)
from programs.reminders import access_message, reminder_kind
from tgbot import scheduler
from tgbot.models import TelegramAccount
from tgbot.telegram_api import SENT

User = get_user_model()
TODAY = date(2026, 12, 4)


def at(day, hh_mm):
    hours, minutes = map(int, hh_mm.split(':'))
    return pytz.timezone('Europe/Moscow').localize(
        datetime(day.year, day.month, day.day, hours, minutes))


class ReminderTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username='anna', email='anna@example.com',
            password='Str0ng-pass-123', gender=User.Gender.FEMALE)
        self.program = TrainingProgram.objects.get(slug='hyrox')
        self.program.is_published = True
        self.program.save()
        ProgramInfo.objects.update_or_create(
            program=self.program,
            defaults={'sport': 'hyrox', 'kind': 'subscription'})
        ProgramPrice.objects.update_or_create(program=self.program,
                                              defaults={'rubles': 2490})
        ProgramDay.objects.bulk_create(
            ProgramDay(program=self.program, day=n, title=f'День {n}',
                       base='x') for n in range(1, 61))

    def join(self, days_ago, paid_until=None):
        return ProgramEnrollment.objects.create(
            user=self.user, program=self.program,
            started_on=TODAY - timedelta(days=days_ago),
            paid_until=paid_until)

    def test_the_free_week(self):
        enrollment = self.join(5)  # day 6 of 7: tomorrow is the last
        self.assertEqual(reminder_kind(enrollment, TODAY), 'trial_ends')
        message = access_message(self.user, TODAY)
        self.assertIn('Hyrox: завтра последний бесплатный день',
                      message.text)
        self.assertIn('Подписка — 2 490 ₽ за 30 дней.', message.text)
        self.assertEqual(message.button,
                         ('Оформить подписку',
                          '/more/online-programs/hyrox/hyrox'))
        self.assertIsNone(reminder_kind(enrollment,
                                        TODAY + timedelta(days=1)))
        self.assertEqual(reminder_kind(enrollment, TODAY + timedelta(days=2)),
                         'access_over')
        self.assertIsNone(reminder_kind(enrollment,
                                        TODAY + timedelta(days=3)))

    def test_a_paid_subscription(self):
        enrollment = self.join(20, paid_until=TODAY + timedelta(days=2))
        self.assertEqual(reminder_kind(enrollment, TODAY), 'paid_ends_3')
        self.assertIn('доступ до 6 декабря — осталось 3 дня',
                      access_message(self.user, TODAY).text)
        self.assertIsNone(reminder_kind(enrollment,
                                        TODAY + timedelta(days=1)))
        self.assertEqual(reminder_kind(enrollment, TODAY + timedelta(days=2)),
                         'paid_ends_1')
        self.assertEqual(reminder_kind(enrollment, TODAY + timedelta(days=3)),
                         'access_over')

    def test_bought_once_stays_open(self):
        ProgramInfo.objects.filter(program=self.program).update(
            kind='once', weeks=8)
        enrollment = ProgramEnrollment.objects.get(
            pk=self.join(20, paid_until=TODAY + timedelta(days=2)).pk)
        for back in range(5):
            self.assertIsNone(reminder_kind(enrollment,
                                            TODAY + timedelta(days=back)))
        enrollment.paid_until = None
        enrollment.started_on = TODAY - timedelta(days=5)
        enrollment.save()
        message = access_message(self.user, TODAY)
        self.assertEqual(message.button[0], 'Купить программу')
        self.assertIn('Программа целиком — 2 490 ₽.', message.text)

    def test_nothing_once_the_program_is_over(self):
        enrollment = self.join(70, paid_until=TODAY)
        self.assertIsNone(reminder_kind(enrollment, TODAY))

    @override_settings(TELEGRAM_REPORT_CARDS=False)
    @mock.patch('tgbot.scheduler.time.sleep')
    @mock.patch('tgbot.scheduler.send_message', return_value=SENT)
    def test_the_bot_sends_it_once_at_noon(self, send, _):
        TelegramAccount.objects.create(user=self.user, telegram_id=42)
        self.join(5)
        kinds = [m.kind for _, m, _ in scheduler.run(now=at(TODAY, '11:50'))]
        self.assertNotIn('trial_ends', kinds)
        kinds = [m.kind for _, m, _ in scheduler.run(now=at(TODAY, '12:05'))]
        self.assertIn('trial_ends', kinds)
        kinds = [m.kind for _, m, _ in scheduler.run(now=at(TODAY, '12:15'))]
        self.assertNotIn('trial_ends', kinds)


class FreeProgramTests(TestCase):
    """Price 0 ₽: the whole program is open, nothing to pay or remind."""

    join = ReminderTests.join

    def setUp(self):
        ReminderTests.setUp(self)
        ProgramPrice.objects.filter(program=self.program).update(rubles=0)
        self.program.refresh_from_db()

    def test_every_day_is_open_after_the_free_week(self):
        from programs.access import day_state, has_paid, is_free
        from programs.staff import status_of

        enrollment = self.join(20)  # day 21, never paid
        self.assertTrue(is_free(self.program))
        self.assertTrue(has_paid(enrollment, TODAY))
        self.assertEqual(day_state(21, enrollment, TODAY), 'open')
        self.assertEqual(day_state(22, enrollment, TODAY), 'later')
        self.assertEqual(status_of(enrollment, TODAY), 'free')

    def test_no_payment_reminders(self):
        for days_ago in (5, 6, 7, 20):
            enrollment = self.join(days_ago)
            self.assertIsNone(reminder_kind(enrollment, TODAY))
            enrollment.delete()
        self.assertIsNone(access_message(self.user, TODAY))

    def test_no_price_is_not_free(self):
        from programs.access import is_free

        ProgramPrice.objects.filter(program=self.program).delete()
        self.program.refresh_from_db()
        program = TrainingProgram.objects.get(pk=self.program.pk)
        self.assertFalse(is_free(program))
