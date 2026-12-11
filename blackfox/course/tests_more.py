"""«Дальше: дни 15–40»: the question, «получилось?» in the app and in the
bot's evening message."""

from datetime import date, timedelta
from unittest import mock

from django.utils import timezone
from rest_framework.test import APITestCase

from course.bot import check_message, handle, heading, lesson_message
from course.lessons_15_40 import LESSONS
from course.models import ActionCheck, Enrollment, Lesson, LessonRead
from course.tests import make


class LessonsTests(APITestCase):

    def test_every_lesson_has_a_question_and_sources(self):
        self.assertEqual([lesson['day'] for lesson in LESSONS],
                         list(range(15, 41)))
        for lesson in Lesson.objects.filter(day__gte=15):
            quiz = lesson.quiz
            self.assertTrue(lesson.sources and lesson.body, lesson.day)
            self.assertIn(quiz['answer'], range(len(quiz['options'])))
            self.assertTrue(quiz['explain'], lesson.day)
        self.assertFalse(Lesson.objects.get(day=33).check_action)
        self.assertTrue(Lesson.objects.get(day=17).check_action)

    def test_headings(self):
        self.assertEqual(heading(3, 40), 'Первые 14 дней · урок 3 из 14')
        self.assertEqual(heading(17, 40), 'Дальше · урок 17 из 40')


class AppTests(APITestCase):

    def setUp(self):
        self.anna = make('anna')
        Enrollment.objects.create(user=self.anna,
                                  started_on=date.today() - timedelta(days=16))
        self.client.force_authenticate(self.anna)

    def test_lesson_has_the_question_and_the_check(self):
        data = self.client.get('/api/course/lessons/17/').json()
        self.assertEqual(data['quiz']['answer'], 1)
        self.assertEqual(len(data['quiz']['options']), 3)
        self.assertTrue(data['check_action'])
        self.assertIsNone(data['action_done'])

        url = '/api/course/lessons/17/action/'
        self.assertEqual(self.client.post(url, {'done': 'yes'},
                                          format='json').status_code, 400)
        response = self.client.post(url, {'done': True}, format='json')
        self.assertEqual(response.json(), {'day': 17, 'action_done': True})
        data = self.client.get('/api/course/lessons/17/').json()
        self.assertTrue(data['action_done'])

    def test_no_check_before_reading(self):
        response = self.client.post('/api/course/lessons/30/action/',
                                    {'done': True}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_a_broken_question_from_the_admin_is_left_out(self):
        Lesson.objects.filter(day=17).update(quiz={'question': 'x'})
        self.assertIsNone(
            self.client.get('/api/course/lessons/17/').json()['quiz'])


class BotTests(APITestCase):

    def setUp(self):
        self.anna = make('anna')
        Enrollment.objects.create(user=self.anna,
                                  started_on=date.today() - timedelta(days=16))

    def read(self, day):
        return LessonRead.objects.create(
            user=self.anna, lesson=Lesson.objects.get(day=day))

    def test_the_morning_lesson_of_the_second_part(self):
        for day in range(1, 17):
            self.read(day)
        message = lesson_message(self.anna, date.today())
        self.assertIn('Дальше · урок 17 из 40', message.text)

    def test_evening_question_about_the_lesson_read_today(self):
        self.assertIsNone(check_message(self.anna, date.today()))
        self.read(17)
        message = check_message(self.anna, date.today())
        self.assertIn('Получилось?', message.text)
        buttons = message.markup['inline_keyboard'][0]
        self.assertEqual(buttons[0]['callback_data'], 'lesson:done:17')

        toast, text = handle(self.anna, 'lesson:skip:17')
        self.assertEqual(toast, 'Ничего страшного')
        self.assertFalse(ActionCheck.objects.get(user=self.anna).done)
        self.assertIsNone(check_message(self.anna, date.today()))
        self.assertIsNone(handle(self.anna, 'lesson:what:17'))

    def test_no_question_for_nothing_to_do_or_yesterday(self):
        self.read(33)
        self.assertIsNone(check_message(self.anna, date.today()))
        LessonRead.objects.filter(user=self.anna).delete()
        read = self.read(17)
        LessonRead.objects.filter(pk=read.pk).update(
            read_at=timezone.now() - timedelta(days=2))
        self.assertIsNone(check_message(self.anna, date.today()))

    @mock.patch('tgbot.scheduler.refresh_diary')
    def test_scheduler_asks_in_the_evening(self, _):
        from tgbot.models import NotificationSettings
        from tgbot.scheduler import due_messages

        self.read(17)
        prefs = NotificationSettings(user=self.anna, daily_report=False,
                                     weekly_report=False,
                                     checkin_reminder=False, reminders=False)
        evening = timezone.localtime().replace(hour=20, minute=40)
        kinds = [m.kind for m, _ in due_messages(self.anna, prefs, evening,
                                                 refresh=False)]
        self.assertIn('lesson_check', kinds)
