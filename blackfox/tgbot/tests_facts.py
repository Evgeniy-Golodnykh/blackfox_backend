from datetime import date, timedelta
from unittest import mock

from django.test import SimpleTestCase, TestCase, override_settings

from tgbot.facts import ORDER, TOPICS, fact, pick, topic_of


@override_settings(TELEGRAM_REPORT_CARDS=False)
@mock.patch('tgbot.scheduler.time.sleep')
@mock.patch('tgbot.scheduler.refresh_diary')
@mock.patch('tgbot.scheduler.send_message')
class FactTests(TestCase):
    """Tuesday and Friday at 13:00: a fact, fitted to the week."""

    TUESDAY, WEDNESDAY, FRIDAY = (date(2026, 12, 8), date(2026, 12, 9),
                                  date(2026, 12, 11))

    def setUp(self):
        from tgbot.models import TelegramAccount
        from tgbot.tests_notifications import make_client

        self.user = make_client('anna')
        TelegramAccount.objects.create(user=self.user, telegram_id=888)

    def facts(self, send):
        return [c.args[1] for c in send.call_args_list
                if c.args[1].startswith('💡')]

    def run_at(self, day, time='13:05'):
        from tgbot import scheduler
        from tgbot.tests_notifications import moscow
        scheduler.run(moscow(day, time), refresh=False)

    def week(self, before, **food):
        from tgbot.tests_notifications import eat
        for n in range(1, 8):
            eat(self.user, before - timedelta(days=n), **food)

    def sent_keys(self):
        from tgbot.models import NotificationLog
        return list(NotificationLog.objects.filter(kind='fact')
                    .order_by('sent_at', 'id')
                    .values_list('detail', flat=True))

    def test_twice_a_week_in_turn_when_nothing_stands_out(self, send, *_):
        from tgbot.telegram_api import SENT

        send.return_value = SENT
        self.run_at(self.TUESDAY, '12:50')
        self.assertFalse(self.facts(send))
        self.run_at(self.TUESDAY)
        self.run_at(self.TUESDAY, '13:20')
        self.run_at(self.WEDNESDAY)
        self.assertEqual(len(self.facts(send)), 1)
        self.run_at(self.FRIDAY)
        first, second = self.facts(send)
        self.assertIn(fact(ORDER[0])[0], first)
        self.assertIn(fact(ORDER[1])[0], second)
        self.assertNotIn('<i>', first)
        self.assertEqual(self.sent_keys(), ORDER[:2])
        self.assertTrue(send.call_args.kwargs['html'])
        self.assertIsNone(send.call_args.kwargs['markup'])

    def test_off_with_its_switch(self, send, *_):
        from tgbot.models import NotificationSettings
        from tgbot.telegram_api import SENT

        send.return_value = SENT
        NotificationSettings.objects.create(user=self.user, facts=False)
        self.run_at(self.TUESDAY)
        self.assertFalse(self.facts(send))

    def test_little_protein_brings_protein_but_not_twice_running(
            self, send, *_):
        from tgbot.telegram_api import SENT

        send.return_value = SENT
        self.week(self.FRIDAY, protein=90)
        self.run_at(self.TUESDAY)
        self.run_at(self.FRIDAY)
        first, second = self.facts(send)
        self.assertIn(fact('protein-1')[0], first)
        self.assertIn('белка в среднем 90 г в день при норме 140 г', first)
        self.assertEqual(self.sent_keys()[0], 'protein-1')
        self.assertNotEqual(topic_of(self.sent_keys()[1]), 'protein')
        self.assertNotIn('белка в среднем', second)

    def test_a_jump_on_the_scales_explains_the_water(self, send, *_):
        from tgbot.telegram_api import SENT
        from tgbot.tests_notifications import eat

        send.return_value = SENT
        for n in range(2, 8):
            eat(self.user, self.TUESDAY - timedelta(days=n), weight=80)
        eat(self.user, self.TUESDAY - timedelta(days=1), weight=81.2)
        self.run_at(self.TUESDAY)
        (text,) = self.facts(send)
        self.assertIn(fact('weight-1')[0], text)
        self.assertIn('Вес на 1,2 кг выше среднего за неделю', text)

    def test_a_few_days_in_the_diary_bring_counting(self, send, *_):
        from tgbot.telegram_api import SENT
        from tgbot.tests_notifications import eat

        send.return_value = SENT
        eat(self.user, self.TUESDAY - timedelta(days=2))
        eat(self.user, self.TUESDAY - timedelta(days=4))
        self.run_at(self.TUESDAY)
        (text,) = self.facts(send)
        self.assertIn(fact('counting-1')[0], text)
        self.assertIn('2 дн. из 7', text)

    def test_weight_standing_three_weeks_brings_plateau(self, send, *_):
        from tgbot.telegram_api import SENT
        from tgbot.tests_notifications import eat

        send.return_value = SENT
        for n in range(1, 22):
            eat(self.user, self.TUESDAY - timedelta(days=n), weight=80)
        self.run_at(self.TUESDAY)
        (text,) = self.facts(send)
        self.assertIn(fact('plateau-1')[0], text)
        self.assertIn('третью неделю около 80,0 кг', text)

    def test_bad_sleep_in_the_checkins_brings_sleep(self, send, *_):
        from checkins.models import DailyCheckin
        from tgbot.telegram_api import SENT

        send.return_value = SENT
        for n in range(1, 5):
            DailyCheckin.objects.create(
                user=self.user, date=self.TUESDAY - timedelta(days=n),
                sleep=2, wellbeing=3, stress=2, hunger=2)
        self.run_at(self.TUESDAY)
        (text,) = self.facts(send)
        self.assertIn(fact('sleep-1')[0], text)
        self.assertIn('Плохой сон 4 дн. из 4', text)


class PickTests(SimpleTestCase):

    def test_round_goes_through_every_fact_before_repeating(self):
        sent = []
        for _ in ORDER:
            key, _reason = pick(sent)
            sent.append(key)
        self.assertEqual(sorted(sent), sorted(ORDER))
        self.assertEqual(pick(sent), (ORDER[0], None))

    def test_a_topic_used_up_in_this_round_falls_back_to_turn(self):
        sent = [f'alcohol-{n}' for n in range(1, len(TOPICS['alcohol']) + 1)]
        sent.append(ORDER[0])
        key, reason = pick(sent, [('alcohol', 'Повод')])
        self.assertIsNone(reason)
        self.assertNotEqual(topic_of(key), 'alcohol')

    def test_facts_are_short_and_many(self):
        self.assertGreaterEqual(len(ORDER), 80)
        self.assertEqual(len(ORDER), len(set(ORDER)))
        for key in ORDER:
            title, text = fact(key)
            self.assertLess(len(title) + len(text), 300, key)
        # Topics take turns.
        for a, b in zip(ORDER, ORDER[1:]):
            self.assertNotEqual(topic_of(a), topic_of(b))
