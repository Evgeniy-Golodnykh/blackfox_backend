from datetime import date
from unittest import mock

from django.test import SimpleTestCase, TestCase

from recap.bot import opening, ready_message
from recap.periods import opened_on, phrase

DEC_1 = date(2026, 12, 1)


class OpeningTests(SimpleTestCase):

    def test_the_day_after_a_period_and_the_year_on_15_december(self):
        self.assertEqual(opened_on('month', date(2026, 11, 1)), DEC_1)
        self.assertEqual(opened_on('year', date(2026, 1, 1)),
                         date(2026, 12, 15))
        self.assertEqual(opening(DEC_1), [('month', date(2026, 11, 1))])
        self.assertEqual(opening(date(2026, 12, 15)),
                         [('year', date(2026, 1, 1))])

    def test_new_year_announces_the_longest_first(self):
        self.assertEqual(opening(date(2027, 1, 1)), [
            ('half', date(2026, 7, 1)), ('quarter', date(2026, 10, 1)),
            ('month', date(2026, 12, 1)),
        ])

    def test_a_day_or_two_late_but_not_more(self):
        self.assertEqual(opening(date(2026, 12, 3)),
                         [('month', date(2026, 11, 1))])
        self.assertEqual(opening(date(2026, 12, 4)), [])

    def test_phrase_after_za(self):
        self.assertEqual(phrase('month', date(2026, 11, 1)), 'ноябрь')
        self.assertEqual(phrase('quarter', date(2026, 10, 1)), '4 квартал')
        self.assertEqual(phrase('half', date(2026, 7, 1)), '2 полугодие')
        self.assertEqual(phrase('year', date(2026, 1, 1)), '2026 год')


@mock.patch('recap.stats.peers_streaks', return_value=[])
class ReadyMessageTests(TestCase):

    def setUp(self):
        from tgbot.tests_notifications import eat, make_client

        self.user = make_client('anna')
        for n in range(1, 21):
            eat(self.user, date(2026, 11, n),
                calories=2300 if n == 13 else 1900,
                weight=round(80 - (n - 1) * 0.1, 1))

    def test_the_note_with_the_picture_and_the_button(self, _):
        message = ready_message(self.user, DEC_1, set())
        self.assertEqual(message.kind, 'recap')
        self.assertEqual(message.detail, 'month:2026-11-01')
        self.assertTrue(message.text.startswith(
            '🏁 Ваши итоги за ноябрь готовы'))
        self.assertIn('20 дней в дневнике, 95% — в норме.', message.text)
        self.assertIn('Лучшая серия — 12 дней подряд.', message.text)
        self.assertIn('Вес: минус 1,7 кг.', message.text)
        self.assertEqual(message.button,
                         ('Смотреть итоги', '/recap/month/2026-11-01'))
        self.assertEqual(message.share['variant'], 23)
        self.assertEqual(message.share['weight'], -1.7)

    def test_once_per_recap(self, _):
        self.assertIsNone(ready_message(self.user, DEC_1,
                                        {'month:2026-11-01'}))

    def test_not_on_other_days_or_with_too_little(self, _):
        self.assertIsNone(ready_message(self.user, date(2026, 12, 4), set()))
        from training.models import FoodDiary
        FoodDiary.objects.filter(date__gt=date(2026, 11, 5)).delete()
        self.assertIsNone(ready_message(self.user, DEC_1, set()))

    def test_due_at_15_with_the_weekly_switch(self, _):
        from tgbot import scheduler
        from tgbot.models import NotificationSettings
        from tgbot.tests_notifications import moscow

        prefs = NotificationSettings(user=self.user)
        due = scheduler.due_messages(self.user, prefs,
                                     moscow(DEC_1, '15:05'), refresh=False)
        self.assertIn('recap', [m.kind for m, _ in due])
        self.assertNotIn('recap', [m.kind for m, _ in scheduler.due_messages(
            self.user, prefs, moscow(DEC_1, '14:00'), refresh=False)])
        prefs.weekly_report = False
        self.assertNotIn('recap', [m.kind for m, _ in scheduler.due_messages(
            self.user, prefs, moscow(DEC_1, '15:05'), refresh=False)])


@mock.patch('recap.stats.peers_streaks', return_value=[])
class SharePictureTests(TestCase):

    def setUp(self):
        from tgbot.tests_notifications import eat, make_client

        self.user = make_client('anna')
        for n in range(1, 21):
            eat(self.user, date(2026, 11, n), weight=80)

    def test_the_recap_picture_data(self, _):
        from share.data import build

        data = build(self.user, 24,
                     {'kind': 'month', 'start': '2026-11-01'}, DEC_1)
        self.assertEqual(data['head'], 'Итоги месяца')
        self.assertEqual(data['title'], 'Ноябрь 2026')
        self.assertEqual(data['normPct'], 100)
        self.assertEqual(data['streak'], 20)
        self.assertEqual(data['weight'], 0)
        self.assertEqual(data['variant'], 24)

    def test_the_newest_by_default_and_no_open_period(self, _):
        from share.data import build

        self.assertEqual(build(self.user, 23, {}, DEC_1)['title'],
                         'Ноябрь 2026')
        with self.assertRaises(ValueError):
            build(self.user, 23, {'kind': 'month', 'start': '2026-12-01'},
                  DEC_1)

    def test_options_and_the_fresh_recap_invite(self, _):
        from share.data import options

        found = options(self.user, date(2026, 12, 3))
        self.assertEqual(found['recaps'], [{'kind': 'month',
                                            'start': '2026-11-01',
                                            'title': 'Ноябрь 2026'}])
        self.assertEqual(found['reason']['variant'], 23)
        self.assertEqual(found['reason']['title'],
                         'Итоги за ноябрь готовы — покажите их 🏁')
        later = options(self.user, date(2026, 12, 9))
        self.assertNotEqual((later['reason'] or {}).get('variant'), 23)
