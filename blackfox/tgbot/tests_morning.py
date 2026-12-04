import io
from unittest import mock

from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APITestCase

from supplements.models import SupplementLog
from supplements.tests import TODAY, add, moscow
from tgbot import scheduler
from tgbot.models import NotificationLog, NotificationSettings, TelegramAccount
from tgbot.telegram_api import SENT
from tgbot.tests import SECRET, WEBHOOK_URL
from tgbot.tests_notifications import TG_ID, make_client
from training.models import FoodDiary


@override_settings(APP_BASE_URL='https://app.example.test',
                   TELEGRAM_REPORT_CARDS=False)
@mock.patch('tgbot.scheduler.send_message', return_value=SENT)
@mock.patch('tgbot.scheduler.time.sleep', new=lambda _: None)
class MorningTests(TestCase):

    def setUp(self):
        self.anna = make_client()
        TelegramAccount.objects.create(user=self.anna, telegram_id=TG_ID)
        NotificationSettings.objects.create(
            user=self.anna, daily_report=False, weekly_report=False,
            checkin_reminder=True, checkin_time='08:00', reminders=False)
        add(self.anna, 'vitamin_d', 'morning', '2000 МЕ')

    def test_greets_by_name(self, send):
        self.anna.first_name = 'Анна'
        self.anna.save(update_fields=['first_name'])
        scheduler.run(now=moscow(TODAY, '08:05'), refresh=False)
        self.assertTrue(
            send.call_args.args[1].startswith('☀️ Доброе утро, Анна!'))

    def test_checkin_and_supplements_go_as_one(self, send):
        results = scheduler.run(now=moscow(TODAY, '08:05'), refresh=False)
        self.assertEqual(len(results), 1)
        self.assertEqual(send.call_count, 1)
        text = send.call_args.args[1]
        self.assertTrue(text.startswith('☀️ Доброе утро!'))
        self.assertIn('Чек-ин', text)
        self.assertIn('vitamin_d — 2000 МЕ', text)
        rows = send.call_args.kwargs['markup']['inline_keyboard']
        self.assertEqual(rows[0][0]['text'], '📝 Чек-ин')
        self.assertEqual(rows[1][0]['callback_data'],
                         'suppm:taken:morning:2026-11-23')
        self.assertEqual(set(NotificationLog.objects.filter(
            user=self.anna, date=TODAY).values_list('kind', flat=True)),
            {'checkin', 'supp_morning'})
        self.assertEqual(scheduler.run(now=moscow(TODAY, '08:15'),
                                       refresh=False), [])

    def test_a_single_one_stays_as_it_was(self, send):
        NotificationSettings.objects.filter(user=self.anna).update(
            checkin_reminder=False)
        results = scheduler.run(now=moscow(TODAY, '08:05'), refresh=False)
        self.assertEqual([m.kind for _, m, _ in results], ['supp_morning'])
        self.assertIn('время добавок', send.call_args.args[1])

    def test_failed_send_frees_every_kind(self, send):
        send.return_value = 'failed'
        scheduler.run(now=moscow(TODAY, '08:05'), refresh=False)
        self.assertFalse(NotificationLog.objects.exists())


@override_settings(TELEGRAM_BOT_TOKEN='123:t', TELEGRAM_WEBHOOK_SECRET=SECRET,
                   APP_BASE_URL='https://app.example.test')
class MorningTapTests(APITestCase):

    @mock.patch('tgbot.views.edit_message', return_value=SENT)
    def test_tap_edits_only_the_supplements_part(self, edit):
        anna = make_client()
        TelegramAccount.objects.create(user=anna, telegram_id=TG_ID)
        add(anna, 'vitamin_d', 'morning')
        checkin = {'text': '📝 Чек-ин',
                   'web_app': {'url': 'https://app.example.test/quick-add'}}
        tick = {'text': '✅ БАД принял',
                'callback_data': 'suppm:taken:morning:2026-11-23'}
        answer = self.client.post(WEBHOOK_URL, {
            'update_id': 5, 'callback_query': {
                'id': '7', 'data': tick['callback_data'],
                'from': {'id': TG_ID},
                'message': {
                    'message_id': 42, 'chat': {'id': TG_ID},
                    'text': '☀️ Доброе утро!\n\n💊 Добавки утром:\n• vitamin_d',
                    'reply_markup': {'inline_keyboard': [[checkin], [tick]]},
                }}}, format='json',
            HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=SECRET).json()
        self.assertEqual(answer['text'], 'Принято ✅')
        _, message_id, text, markup = edit.call_args.args
        self.assertEqual(message_id, 42)
        self.assertIn('💊 Добавки утром · Принято ✅', text)
        self.assertEqual(markup, {'inline_keyboard': [[checkin]]})
        self.assertTrue(SupplementLog.objects.filter(
            date=TODAY, status='taken').exists())


class ManualFoodTests(APITestCase):
    URL = '/api/fooddiary/manual/'

    def setUp(self):
        self.anna = make_client(fatsecret=False)
        self.client.force_authenticate(self.anna)

    @mock.patch('training.manual.local_today', return_value=TODAY)
    def test_day_totals_saved_and_replaced(self, _):
        first = self.client.post(self.URL, {
            'date': '2026-11-23', 'calories': 1850, 'protein': 120,
            'fat': 60, 'carbohydrate': 200}, format='json')
        self.assertEqual(first.status_code, 201)
        again = self.client.post(self.URL, {
            'date': '2026-11-23', 'calories': 1900}, format='json')
        self.assertEqual(again.status_code, 200)
        row = FoodDiary.objects.get(user=self.anna)
        self.assertEqual(row.calories_actual, 1900)
        self.assertIsNone(row.protein_actual)
        self.assertEqual(row.calories_target, 2000)
        self.assertEqual(row.protein_target, 140)

    @mock.patch('training.manual.local_today', return_value=TODAY)
    def test_no_future_no_fatsecret_users(self, _):
        self.assertEqual(self.client.post(self.URL, {
            'date': '2026-11-24', 'calories': 100}, format='json'
        ).status_code, 400)
        self.anna.fatsecret_token, self.anna.fatsecret_secret = 't', 's'
        self.anna.save()
        self.assertEqual(self.client.post(self.URL, {
            'date': '2026-11-23', 'calories': 100}, format='json'
        ).status_code, 400)
        self.assertFalse(FoodDiary.objects.exists())


@override_settings(TELEGRAM_BOT_TOKEN='123:t', TELEGRAM_NOTIFY_CHAT_ID='-100')
class FeedbackTests(APITestCase):
    URL = '/api/feedback/'

    def setUp(self):
        self.client.force_authenticate(make_client())

    def png(self):
        out = io.BytesIO()
        Image.new('RGB', (2400, 1200), 'red').save(out, 'PNG')
        out.seek(0)
        out.name = 'screen.png'
        return out

    @mock.patch('tgbot.feedback.threading.Thread')
    def test_text_and_screenshot_go_to_the_owner(self, thread):
        response = self.client.post(self.URL, {
            'text': 'Кнопка не жмётся', 'kind': 'bug', 'screen': 'Сегодня',
            'image': self.png()}, format='multipart')
        self.assertEqual(response.status_code, 201)
        chat, text, jpeg = thread.call_args.kwargs['args']
        self.assertEqual(chat, '-100')
        self.assertIn('Что-то не так от anna (клиент', text)
        self.assertIn('Экран: Сегодня', text)
        self.assertIn('Кнопка не жмётся', text)
        self.assertEqual(Image.open(io.BytesIO(jpeg)).size, (1600, 800))

    @mock.patch('tgbot.feedback.threading.Thread')
    def test_empty_or_broken(self, thread):
        self.assertEqual(self.client.post(self.URL, {'text': ' '}
                                          ).status_code, 400)
        broken = io.BytesIO(b'not an image')
        broken.name = 'x.png'
        self.assertEqual(self.client.post(self.URL, {
            'text': 'hi', 'image': broken}, format='multipart'
        ).status_code, 400)
        thread.assert_not_called()

    @mock.patch('tgbot.feedback.send_photo', return_value=SENT)
    @mock.patch('tgbot.feedback.send_message', return_value=SENT)
    def test_deliver(self, send, photo):
        from tgbot.feedback import deliver
        deliver('-100', 'text', b'jpeg')
        send.assert_called_once_with('-100', 'text')
        photo.assert_called_once()
