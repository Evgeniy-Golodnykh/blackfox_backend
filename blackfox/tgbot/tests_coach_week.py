from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from checkins.models import DailyCheckin
from tgbot import coach_week, scheduler
from tgbot.models import NotificationLog, NotificationSettings, TelegramAccount
from tgbot.telegram_api import SENT
from training.models import Project

from tgbot.tests_notifications import TODAY, eat, moscow

User = get_user_model()
WEEK = [TODAY - timedelta(days=i) for i in range(1, 8)]  # 16–22 Nov


def make_coach():
    return User.objects.create_user(
        username='coach', email='coach@example.com', password='Str0ng-pass-1',
        gender=User.Gender.MALE, role=User.Roles.COACH, first_name='Олег',
    )


def make_client(coach, username, first_name):
    user = User.objects.create_user(
        username=username, email=f'{username}@example.com',
        password='Str0ng-pass-1', gender=User.Gender.FEMALE,
        role=User.Roles.USER, first_name=first_name,
        fatsecret_token='t', fatsecret_secret='s',
    )
    Project.objects.create(
        user=user, coach=coach, start_date=TODAY - timedelta(days=60),
        start_weight=84, target_weight=75, target_calories=2000,
        target_carbohydrate=210, target_fat=70, target_fiber=25,
        target_protein=140, target_sugar=50,
    )
    return user


class CoachSummaryTests(TestCase):

    def setUp(self):
        self.coach = make_coach()

    def test_no_clients_no_message(self):
        self.assertIsNone(coach_week.coach_summary(self.coach, TODAY))

    def test_groups(self):
        quiet = make_client(self.coach, 'quiet', 'Анна')
        for day in WEEK[:3]:  # 4 days of the week without food
            eat(quiet, day)
        over = make_client(self.coach, 'over', 'Иван')
        for day in WEEK:
            eat(over, day, calories=2500)
        tired = make_client(self.coach, 'tired', 'Мария')
        for day in WEEK:
            eat(tired, day)
        for day in WEEK[:3]:
            DailyCheckin.objects.create(user=tired, date=day, sleep=1,
                                        wellbeing=3, stress=5, hunger=3)
        star = make_client(self.coach, 'star', 'Дима')
        for day in WEEK:
            eat(star, day, weight=80)

        message = coach_week.coach_summary(self.coach, TODAY)

        self.assertEqual(message.kind, 'coach_week')
        self.assertTrue(message.html)
        text = message.text
        self.assertIn('Клиенты за неделю · 16–22 ноября', text)
        self.assertIn('4 клиента · 3 вели дневник все 7 дней', text)
        self.assertIn('🔴 Написать в первую очередь', text)
        self.assertIn('<b>Анна</b> — нет записей еды 4 из 7 дней', text)
        self.assertIn('<b>Иван</b> — калории выше нормы 7 дней, '
                      'в среднем +25%', text)
        self.assertIn('<b>Мария</b> — сон 1 и стресс 5 в чек-инах', text)
        self.assertIn('🟢 Можно похвалить', text)
        self.assertIn('<b>Дима</b> — 7 из 7 дней в норме', text)
        self.assertNotIn('Никому не нужно', text)

    def test_all_fine(self):
        star = make_client(self.coach, 'star', 'Дима')
        for day in WEEK:
            eat(star, day)
        text = coach_week.coach_summary(self.coach, TODAY).text
        self.assertIn('✅ Никому не нужно срочно писать.', text)
        self.assertNotIn('ровная неделя', text)

    def test_names_escaped_and_long_groups_cut(self):
        for i in range(7):
            make_client(self.coach, f'c{i}', f'<b{i}>')
        text = coach_week.coach_summary(self.coach, TODAY).text
        self.assertIn('&lt;b0&gt;', text)
        self.assertNotIn('<b0>', text)
        self.assertIn('…и ещё 2', text)

    def test_waiting_for_plan(self):
        from coaching.models import CoachClient

        new = User.objects.create_user(
            username='new', email='new@example.com', password='Str0ng-pass-1',
            gender=User.Gender.FEMALE, role=User.Roles.USER, first_name='Катя',
        )
        link = CoachClient.objects.create(coach=self.coach, client=new)
        CoachClient.objects.filter(pk=link.pk).update(
            joined_at=moscow(TODAY - timedelta(days=3), '10:00'))
        text = coach_week.coach_summary(self.coach, TODAY).text
        self.assertIn('<b>Катя</b> — ждёт плана 3 дня', text)


@override_settings(TELEGRAM_REPORT_CARDS=False)
@mock.patch('tgbot.scheduler.time.sleep')
@mock.patch('tgbot.scheduler.send_message', return_value=SENT)
class CoachScheduleTests(TestCase):

    def setUp(self):
        self.coach = make_coach()
        TelegramAccount.objects.create(user=self.coach, telegram_id=777)
        client = make_client(self.coach, 'anna', 'Анна')
        for day in WEEK:
            eat(client, day)

    def test_monday_ten_once(self, send, _sleep):
        scheduler.run(moscow(TODAY, '09:50'), refresh=False)
        send.assert_not_called()
        scheduler.run(moscow(TODAY, '10:05'), refresh=False)
        scheduler.run(moscow(TODAY, '10:15'), refresh=False)
        coach_calls = [c for c in send.call_args_list if c.args[0] == 777]
        self.assertEqual(len(coach_calls), 1)
        self.assertTrue(coach_calls[0].kwargs['html'])
        self.assertTrue(NotificationLog.objects.filter(
            user=self.coach, kind='coach_week', date=TODAY).exists())

    def test_switched_off(self, send, _sleep):
        NotificationSettings.objects.create(user=self.coach,
                                            weekly_report=False)
        scheduler.run(moscow(TODAY, '10:05'), refresh=False)
        self.assertFalse([c for c in send.call_args_list if c.args[0] == 777])

    def test_not_on_tuesday(self, send, _sleep):
        scheduler.run(moscow(TODAY + timedelta(days=1), '10:05'),
                      refresh=False)
        self.assertFalse([c for c in send.call_args_list if c.args[0] == 777])

    def test_example_now(self, send, _sleep):
        self.assertEqual(scheduler.send_now(self.coach, 'coach_week',
                                            moscow(TODAY, '15:00')), SENT)


@override_settings(TELEGRAM_REPORT_CARDS=False)
@mock.patch('tgbot.scheduler.time.sleep')
@mock.patch('tgbot.scheduler.refresh_diary')
@mock.patch('tgbot.scheduler.send_message', return_value=SENT)
class StreakMilestoneTests(TestCase):

    def setUp(self):
        from tgbot.tests_notifications import make_client as client
        self.user = client('anna')
        TelegramAccount.objects.create(user=self.user, telegram_id=888)

    def streak(self, days):
        for back in range(days):
            eat(self.user, TODAY - timedelta(days=back))

    def texts(self, send):
        return [c.args[1] for c in send.call_args_list]

    def test_congratulates_on_day_14_once(self, send, _refresh, _sleep):
        self.streak(14)
        scheduler.run(moscow(TODAY, '21:05'), refresh=False)
        scheduler.run(moscow(TODAY, '21:15'), refresh=False)
        texts = self.texts(send)
        congrats = [t for t in texts if 'подряд в норме!' in t]
        self.assertEqual(len(congrats), 1)
        self.assertTrue(congrats[0].startswith('🔥 14 дней подряд в норме!'))
        self.assertIn('Следующая цель — 30 дней', congrats[0])
        # Before the day's report.
        self.assertLess(texts.index(congrats[0]),
                        next(i for i, t in enumerate(texts)
                             if t.startswith('📊')))
        markup = next(c.kwargs['markup'] for c in send.call_args_list
                      if c.args[1] == congrats[0])
        self.assertIn('variant=19',
                      markup['inline_keyboard'][0][0]['web_app']['url'])

    def test_not_between_milestones(self, send, _refresh, _sleep):
        self.streak(10)
        scheduler.run(moscow(TODAY, '21:05'), refresh=False)
        self.assertFalse([t for t in self.texts(send)
                          if 'подряд в норме!' in t])

    def test_off_with_the_evening_report(self, send, _refresh, _sleep):
        self.streak(7)
        NotificationSettings.objects.create(user=self.user,
                                            daily_report=False)
        scheduler.run(moscow(TODAY, '21:05'), refresh=False)
        self.assertFalse([t for t in self.texts(send)
                          if 'подряд в норме!' in t])

    @override_settings(TELEGRAM_REPORT_CARDS=True)
    @mock.patch('tgbot.scheduler.new_renderer')
    @mock.patch('tgbot.scheduler.send_photo', return_value=SENT)
    @mock.patch('share.render.render', return_value=b'png')
    def test_sent_as_the_picture(self, render, photo, renderer, send,
                                 _refresh, _sleep):
        renderer.return_value.render.return_value = None
        self.streak(7)
        scheduler.run(moscow(TODAY, '21:05'), refresh=False)
        data = render.call_args.args[0]
        self.assertEqual((data['variant'], data['streak'], data['solid']),
                         (19, 7, True))
        self.assertTrue(photo.call_args.args[2].startswith('🔥 7 дней'))
