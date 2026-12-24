from datetime import date, datetime, timedelta
from unittest import mock

import pytz
from django.test import TestCase, override_settings
from rest_framework.test import APITestCase

from supplements.bot import handle
from supplements.models import SupplementItem, SupplementLog
from tgbot import scheduler
from tgbot.models import NotificationSettings, TelegramAccount
from tgbot.telegram_api import SENT
from tgbot.tests import SECRET, WEBHOOK_URL
from tgbot.tests_notifications import TG_ID, make_client

TODAY = date(2026, 11, 23)
URL = '/api/supplements/'


def moscow(day, hh_mm):
    return pytz.timezone('Europe/Moscow').localize(datetime.combine(
        day, datetime.strptime(hh_mm, '%H:%M').time()))


def add(user, code, slot, dose='', days_ago=10):
    item = SupplementItem.objects.create(user=user, code=code, name=code,
                                         dose=dose, slot=slot)
    SupplementItem.objects.filter(pk=item.pk).update(
        created_at=moscow(TODAY - timedelta(days=days_ago), '07:00'))
    item.refresh_from_db()
    return item


@mock.patch('supplements.views.local_today', return_value=TODAY)
class ApiTests(APITestCase):

    def setUp(self):
        self.anna = make_client()
        self.client.force_authenticate(self.anna)

    def post(self, path, data):
        return self.client.post(URL + path, data, format='json')

    def test_schedule_and_ticks(self, _):
        created = self.post('items/', {'code': 'creatine', 'name': 'Креатин',
                                       'dose': '5 г', 'slot': 'morning'})
        self.assertEqual(created.status_code, 201, created.content)
        self.post('items/', {'code': 'beta_alanine', 'name': 'Бета-аланин',
                             'dose': '1,6 г', 'slot': 'morning'})
        self.post('items/', {'code': 'beta_alanine', 'name': 'Бета-аланин',
                             'dose': '1,6 г', 'slot': 'evening'})
        same = self.post('items/', {'code': 'creatine', 'name': 'Креатин',
                                    'slot': 'morning'})
        self.assertEqual(same.status_code, 400)

        data = self.client.get(URL).json()
        self.assertEqual([p['slot'] for p in data['plan']],
                         ['morning', 'evening'])
        self.assertEqual(data['settings']['morning'], '08:00')
        creatine = data['plan'][0]['items'][0]['id']

        data = self.post('log/', {'item': creatine, 'status': 'taken'}).json()
        self.assertEqual(data['plan'][0]['items'][0]['status'], 'taken')
        data = self.post('log/', {'slot': 'evening',
                                  'status': 'skipped'}).json()
        self.assertEqual(data['plan'][1]['items'][0]['status'], 'skipped')
        data = self.post('log/', {'item': creatine, 'status': None}).json()
        self.assertIsNone(data['plan'][0]['items'][0]['status'])
        self.assertEqual(self.post('log/', {
            'item': creatine, 'status': 'taken',
            'date': '2026-11-01'}).status_code, 400)
        self.assertFalse(self.client.get(URL).json()['items'][0]['custom'])

    def test_settings_and_someone_elses_item(self, _):
        self.assertEqual(self.client.patch(URL + 'settings/', {
            'morning': '07:30', 'reminders': False},
            format='json').json()['morning'], '07:30')
        self.assertEqual(self.client.patch(URL + 'settings/', {
            'day': '25:00'}, format='json').status_code, 400)
        other = add(make_client('ivan'), 'omega3', 'day')
        self.assertEqual(self.client.delete(
            f'{URL}items/{other.pk}/').status_code, 404)

    def test_week_and_streak(self, _):
        item = add(self.anna, 'creatine', 'morning', days_ago=10)
        for back in range(1, 4):  # yesterday and the two days before
            SupplementLog.objects.create(item=item, status='taken',
                                         date=TODAY - timedelta(days=back))
        SupplementLog.objects.create(item=item, status='skipped',
                                     date=TODAY - timedelta(days=4))
        stats = self.client.get(URL).json()['stats']
        self.assertEqual(stats['streak'], 3)
        self.assertEqual(stats['week_percent'], 50)  # 3 of 6 finished days


@override_settings(TELEGRAM_REPORT_CARDS=False)
@mock.patch('tgbot.scheduler.time.sleep')
@mock.patch('tgbot.scheduler.refresh_diary')
@mock.patch('tgbot.scheduler.send_message', return_value=SENT)
class ReminderTests(TestCase):

    def setUp(self):
        self.anna = make_client()
        TelegramAccount.objects.create(user=self.anna, telegram_id=TG_ID)
        NotificationSettings.objects.create(
            user=self.anna, daily_report=False, weekly_report=False,
            checkin_reminder=False, reminders=False)
        self.d3 = add(self.anna, 'vitamin_d', 'morning', '2000 МЕ')
        add(self.anna, 'omega3', 'morning')
        add(self.anna, 'magnesium', 'evening')

    def kinds(self, results):
        return [message.kind for _, message, _ in results]

    def test_one_message_per_part_of_the_day_with_buttons(self, send, *_):
        self.assertEqual(scheduler.run(now=moscow(TODAY, '07:55')), [])
        results = scheduler.run(now=moscow(TODAY, '08:05'))
        self.assertEqual(self.kinds(results), ['supp_morning'])
        text = send.call_args.args[1]
        self.assertIn('vitamin_d — 2000 МЕ', text)
        markup = send.call_args.kwargs['markup']
        self.assertEqual(markup['inline_keyboard'][0][0]['callback_data'],
                         'supp:taken:morning:2026-11-23')
        self.assertEqual(scheduler.run(now=moscow(TODAY, '08:15')), [])
        self.assertEqual(self.kinds(scheduler.run(
            now=moscow(TODAY, '21:05'))), ['supp_evening'])

    def test_nothing_when_ticked_or_switched_off(self, send, *_):
        SupplementLog.objects.create(item=self.d3, date=TODAY,
                                     status='taken')
        SupplementLog.objects.create(
            item=SupplementItem.objects.get(code='omega3'), date=TODAY,
            status='skipped')
        self.assertEqual(scheduler.run(now=moscow(TODAY, '08:05')), [])
        from supplements.services import settings_of
        prefs = settings_of(self.anna)
        prefs.reminders = False
        prefs.save()
        self.assertEqual(scheduler.run(now=moscow(TODAY, '21:05')), [])

    def test_tap_ticks_the_part_of_the_day(self, *_):
        answer, text = handle(self.anna, 'supp:taken:morning:2026-11-23')
        self.assertEqual(answer, 'Принято ✅')
        self.assertIn('vitamin_d', text)
        self.assertEqual(SupplementLog.objects.filter(
            date=TODAY, status='taken').count(), 2)
        self.assertIsNone(handle(self.anna, 'supp:eaten:morning:x'))
        self.assertIsNone(handle(self.anna, 'enable_reports'))


@override_settings(TELEGRAM_BOT_TOKEN='123:t', TELEGRAM_WEBHOOK_SECRET=SECRET,
                   APP_BASE_URL='https://app.example.test')
class WebhookTests(APITestCase):

    @mock.patch('tgbot.views.edit_message', return_value=SENT)
    def test_button_in_the_bot(self, edit):
        anna = make_client()
        TelegramAccount.objects.create(user=anna, telegram_id=TG_ID)
        add(anna, 'creatine', 'pre', '5 г')
        answer = self.client.post(WEBHOOK_URL, {
            'update_id': 3, 'callback_query': {
                'id': '9', 'data': 'supp:skipped:pre:2026-11-23',
                'from': {'id': TG_ID},
                'message': {'message_id': 41, 'chat': {'id': TG_ID}},
            }}, format='json',
            HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=SECRET).json()
        self.assertEqual(answer['text'], 'Пропущено')
        self.assertEqual(edit.call_args.args[:2], (TG_ID, 41))
        self.assertTrue(SupplementLog.objects.filter(
            date=TODAY, status='skipped').exists())


class CoachTests(APITestCase):
    """The coach sees the client's intake and recommends a supplement; the
    client adds it or says «not now»."""

    def setUp(self):
        from coaching.models import CoachClient

        self.anna = make_client()
        self.fox = make_client('fox')
        self.fox.role = self.fox.Roles.COACH
        self.fox.save()
        CoachClient.objects.create(client=self.anna, coach=self.fox)
        self.base = '/api/coach/clients/anna/supplements/'

    @mock.patch('supplements.bot.tell_client')
    def test_recommend_then_answer(self, tell):
        self.client.force_authenticate(self.fox)
        with self.captureOnCommitCallbacks(execute=True):
            data = self.client.post(self.base, {
                'code': 'creatine', 'name': 'Креатин', 'dose': '5 г',
                'slot': 'morning', 'comment': 'Начни с 3 г'},
                format='json').json()
        tell.assert_called_once()
        offer = data['offers'][0]
        self.assertEqual((offer['state'], offer['comment'],
                          offer['recommended_by']['username']),
                         ('offered', 'Начни с 3 г', 'fox'))
        self.assertEqual(data['plan'], [])  # not taken until added

        self.client.force_authenticate(self.anna)
        mine = self.client.get(URL).json()
        self.assertEqual(len(mine['offers']), 1)
        added = self.client.post(f"{URL}items/{offer['id']}/accept/").json()
        self.assertEqual(added['offers'], [])
        self.assertEqual(added['plan'][0]['items'][0]['recommended_by']
                         ['name'], 'fox')

    @mock.patch('supplements.bot.tell_client')
    def test_add_from_catalog_after_declining(self, _):
        payload = {'code': 'omega3', 'name': 'Омега-3', 'slot': 'day'}
        self.client.force_authenticate(self.fox)
        response = self.client.post(self.base, payload, format='json')
        offer = response.json()['offers'][0]
        self.client.force_authenticate(self.anna)
        self.client.post(f"{URL}items/{offer['id']}/decline/")
        response = self.client.post(URL + 'items/', payload, format='json')
        self.assertEqual(response.status_code, 201)
        response = self.client.post(URL + 'items/', payload, format='json')
        self.assertEqual(response.status_code, 400)
        items = self.client.get(URL).json()['items']
        self.assertEqual(len(items), 1)
        self.assertIsNone(items[0]['recommended_by'])

    @mock.patch('supplements.bot.tell_client')
    def test_decline_withdraw_and_access(self, _):
        self.client.force_authenticate(self.fox)
        offer = self.client.post(self.base, {
            'code': 'omega3', 'name': 'Омега-3', 'slot': 'day'},
            format='json').json()['offers'][0]
        self.client.force_authenticate(self.anna)
        self.client.post(f"{URL}items/{offer['id']}/decline/")
        self.assertEqual(self.client.get(URL).json()['offers'], [])
        self.client.force_authenticate(self.fox)
        seen = self.client.get(self.base).json()
        self.assertEqual(seen['declined'][0]['code'], 'omega3')
        self.client.delete(f"{self.base}{offer['id']}/")
        self.assertEqual(self.client.get(self.base).json()['declined'], [])
        # Not their client — no access.
        make_client('ivan')
        self.assertEqual(self.client.get(
            '/api/coach/clients/ivan/supplements/').status_code, 403)
        self.client.force_authenticate(self.anna)
        self.assertEqual(self.client.get(self.base).status_code, 403)

    @mock.patch('supplements.bot.tell_client')
    def test_a_recommendation_shows_the_hidden_block(self, _):
        self.client.force_authenticate(self.anna)
        self.client.patch(URL + 'settings/', {'hidden': True},
                          format='json')
        self.assertTrue(self.client.get(URL).json()['settings']['hidden'])
        self.client.force_authenticate(self.fox)
        self.client.post(self.base, {'code': 'vitamin_d', 'name': 'D',
                                     'slot': 'morning'}, format='json')
        self.client.force_authenticate(self.anna)
        self.assertFalse(self.client.get(URL).json()['settings']['hidden'])


@mock.patch('supplements.views.local_today', return_value=TODAY)
class HistoryTests(APITestCase):

    def test_dots_and_each_supplement(self, _):
        anna = make_client()
        creatine = add(anna, 'creatine', 'morning', days_ago=20)
        custom = add(anna, 'custom_zinc', 'evening', days_ago=20)
        for back in range(1, 11):
            day = TODAY - timedelta(days=back)
            SupplementLog.objects.create(item=creatine, date=day,
                                         status='taken')
            SupplementLog.objects.create(item=custom, date=day,
                                         status='taken' if back % 2
                                         else 'skipped')
        self.client.force_authenticate(anna)
        data = self.client.get(URL).json()
        history = data['history']
        self.assertEqual(len(history['days']), 14)
        self.assertEqual([d['taken'] for d in history['days'][-3:]], [1, 2, 0])
        self.assertEqual(history['days'][-1]['total'], 2)
        self.assertIsNone(history['days'][-1]['state'])  # today, not over
        self.assertEqual(history['days'][-2]['state'], 'all')  # yesterday
        self.assertEqual(history['days'][-3]['state'], 'part')
        self.assertEqual(history['days'][0]['state'], 'none')
        shares = {row['code']: row['percent']
                  for row in history['by_supplement']}
        # Of the 20 days since added.
        self.assertEqual(shares, {'creatine': 50, 'custom_zinc': 25})
        self.assertTrue(data['items'][1]['custom'])
