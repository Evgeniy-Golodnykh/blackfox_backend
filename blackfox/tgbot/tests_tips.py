from datetime import date, timedelta
from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from tgbot.facts import ORDER, TOPICS, fits, goal_of_user
from training.models import Project
from tgbot.models import NotificationLog
from tgbot.tests_notifications import eat, make_client
from tgbot.tips import day_tips

TODAY = date(2026, 12, 11)


class DayTipsTests(TestCase):

    def setUp(self):
        self.user = make_client('anna')

    def test_fitted_to_the_week_one_per_topic(self):
        for n in range(1, 8):
            eat(self.user, TODAY - timedelta(days=n), protein=80)
        tips = day_tips(self.user, TODAY)
        self.assertEqual(tips[0]['topic'], 'protein')
        self.assertEqual(tips[0]['tag'], 'Белок')
        self.assertIn('белка', tips[0]['reason'])
        self.assertTrue(tips[0]['title'] and tips[0]['text'])
        self.assertEqual(len({t['topic'] for t in tips}), len(tips))
        self.assertLessEqual(len(tips), 3)

    def test_same_all_day_and_new_the_next(self):
        for n in range(1, 9):
            eat(self.user, TODAY - timedelta(days=n), protein=80)
        first = day_tips(self.user, TODAY)[0]['key']
        self.assertEqual(day_tips(self.user, TODAY)[0]['key'], first)
        for n in range(1, 9):
            eat(self.user, TODAY - timedelta(days=n + 8), protein=80)
        tomorrow = TODAY + timedelta(days=1)
        eat(self.user, TODAY, protein=80)
        self.assertNotEqual(day_tips(self.user, tomorrow)[0]['key'], first)

    def test_nothing_to_fit_gives_a_fact_of_the_day(self):
        for n in range(1, 8):
            eat(self.user, TODAY - timedelta(days=n))
        tips = day_tips(self.user, TODAY)
        self.assertEqual(len(tips), 1)
        self.assertIsNone(tips[0]['reason'])
        # Only the facts that fit the client's goal take turns.
        order = [k for k in ORDER if fits(k, goal_of_user(self.user))]
        self.assertEqual(tips[0]['key'], order[TODAY.toordinal() % len(order)])

    def test_gaining_and_eating_short(self):
        Project.objects.filter(user=self.user).update(goal='gain')
        for n in range(1, 8):
            eat(self.user, TODAY - timedelta(days=n), calories=1500)
        tips = day_tips(self.user, TODAY)
        self.assertEqual(tips[0]['topic'], 'gain')
        self.assertEqual(tips[0]['tag'], 'Набор массы')
        self.assertNotIn('calories', [t['topic'] for t in tips])

    def test_off_goal_topics_never_come(self):
        Project.objects.filter(user=self.user).update(goal='lose')
        for n in range(1, 8):
            eat(self.user, TODAY - timedelta(days=n))
        for d in range(40):
            key = day_tips(self.user, TODAY + timedelta(days=d))[0]['key']
            self.assertFalse(key.startswith(('gain-', 'keep-')), key)

    def test_hunger_is_its_own_topic(self):
        from checkins.models import DailyCheckin

        for n in range(1, 8):
            eat(self.user, TODAY - timedelta(days=n))
            DailyCheckin.objects.create(
                user=self.user, date=TODAY - timedelta(days=n), sleep=4,
                wellbeing=4, stress=2, hunger=5)
        tips = day_tips(self.user, TODAY)
        self.assertEqual(tips[0]['tag'], 'Голод и сытость')

    def test_not_what_the_bot_sent_today(self):
        for n in range(1, 8):
            eat(self.user, TODAY - timedelta(days=n), protein=80)
        key = day_tips(self.user, TODAY)[0]['key']
        NotificationLog.objects.create(user=self.user, kind='fact',
                                       date=TODAY, detail=key)
        self.assertNotEqual(day_tips(self.user, TODAY)[0]['key'], key)
        self.assertEqual(day_tips(self.user, TODAY)[0]['topic'], 'protein')
        self.assertGreater(len(TOPICS['protein']), 1)

    @mock.patch('tgbot.views.dj_timezone.localdate', return_value=TODAY)
    def test_api_for_clients_only(self, _):
        api = APIClient()
        api.force_authenticate(self.user)
        self.assertEqual(len(api.get('/api/tips/').json()), 1)
        api.force_authenticate(self.user.__class__.objects.get(
            username='anna-coach'))
        self.assertEqual(api.get('/api/tips/').json(), [])
