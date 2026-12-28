import json
from datetime import date, timedelta
from unittest.mock import patch

from django.test import override_settings
from rest_framework.test import APITestCase

from aicoach import coach, context
from aicoach.models import AiMessage
from aicoach.tests import make_user

URL = '/api/ai/memory/'
DAY = date(2026, 12, 21)


@override_settings(AI_PROVIDER='fake', AI_BETA_USERS='')
class MemoryTests(APITestCase):
    def setUp(self):
        self.user = make_user('fox_memory')
        self.other = make_user('fox_second')
        self.client.force_authenticate(self.user)

    def brief(self):
        return context.build(self.user, DAY)['text']

    def test_sources_and_switches(self):
        self.user.ai_memory.create(text='Из формы', source='questionnaire')
        self.user.ai_memory.create(text='Из беседы')
        self.assertIn('Из формы', self.brief())
        self.client.patch(URL, {'use_questionnaire': False}, format='json')
        res = self.client.patch(URL, {'use_diary': False,
                                      'use_questionnaire': 'true'},
                                format='json')
        self.assertFalse(res.data['prefs']['use_questionnaire'])
        self.assertNotIn('Из формы', self.brief())
        self.assertIn('Из беседы', self.brief())
        self.client.patch(URL, {'use_questionnaire': True}, format='json')
        self.assertIn('Из формы', self.brief())

    def test_access(self):
        fact = self.other.ai_memory.create(text='Чужой факт')
        self.assertEqual(self.client.get(URL).data['facts'], [])
        self.assertEqual(self.client.delete(f'{URL}{fact.pk}/').status_code,
                         404)
        self.assertNotIn(fact.text, self.brief())
        self.assertTrue(self.other.ai_memory.exists())
        self.client.force_authenticate(None)
        self.assertIn(self.client.get(URL).status_code, (401, 403))

    @patch('aicoach.coach.complete')
    def test_correction_and_next_reply(self, call):
        self.user.ai_memory.create(text='Бегаю утром', kind='routine')
        call.return_value = json.dumps(dict(text='Понял', remember=[
            dict(text='Бегаю вечером', kind='routine',
                 replaces='Бегаю утром')]))
        url = '/api/ai/messages/'
        reply = self.client.post(url, {'text': 'Теперь бегаю вечером'})
        offer = reply.data['message']['offers'][0]
        self.assertIn('Бегаю утром', self.brief())
        self.assertEqual(self.client.patch(
            f"{URL}{offer['id']}/", dict(offer, from_chat=True),
            format='json').status_code, 200)
        call.return_value = '{"text":"OK"}'
        self.client.post(url, {'text': 'Когда тренироваться?'})
        system = call.call_args.args[2]
        self.assertIn('Бегаю вечером', system)
        self.assertNotIn('Бегаю утром', system)
        fact = self.user.ai_memory.get()
        self.assertEqual(self.client.delete(f'{URL}{fact.pk}/').status_code,
                         204)
        self.assertNotIn('Бегаю вечером', self.brief())

    def test_bad_and_protected(self):
        self.user.ai_memory.create(text='Анкета', source='questionnaire')
        self.user.ai_memory.create(text='Ограничение', kind='limit')
        coach.suggestions(self.user, [
            None, 42, {}, dict(text=['bad']), dict(text='...'),
            dict(text='X', replaces='Анкета'),
            dict(text='Y', replaces='Ограничение', kind='limit'),
            dict(text='Z', replaces='Не существует')], DAY)
        self.assertEqual(self.user.ai_memory.count(), 2)
        self.assertIn('Ограничение', self.brief())

    def test_duplicates_and_renewal(self):
        offers = coach.suggestions(
            self.user, ['Люблю   рис.', 'люблю рис'], DAY)
        self.assertEqual(len(offers), 1)
        self.assertFalse(self.user.ai_memory.exists())
        url = '/api/ai/agreements/'
        data = dict(action='create', text='Утром гуляю', metric='manual',
                    days=1)
        with patch('aicoach.coach.today_of', return_value=DAY):
            self.assertEqual(self.client.post(url, data).status_code, 200)
            data['text'] = 'утром  ГУЛЯЮ.'
            self.assertEqual(self.client.post(url, data).status_code, 400)
        with patch('aicoach.coach.today_of', return_value=DAY + timedelta(1)):
            self.assertEqual(self.client.post(url, data).status_code, 200)

    def test_late_summary(self):
        summary = coach.summary_of(self.user)
        summary.text = 'Прежняя сводка'
        summary.save()
        for i in range(coach.HISTORY + 1):
            AiMessage.objects.create(user=self.user, role='user', text=str(i))

        def slow(*args):
            self.client.delete(URL + 'summary/')
            return '{"summary":"Устаревший ответ"}'

        with patch('aicoach.coach.complete', slow):
            self.assertFalse(coach.summarize(self.user))
        self.assertIsNone(self.client.get(URL).data['summary'])

    def test_invalid_summary(self):
        with patch.object(coach, 'HISTORY', 0):
            AiMessage.objects.create(user=self.user, role='user', text='X')
            with patch('aicoach.coach.complete', return_value='{"text":"X"}'):
                self.assertFalse(coach.summarize(self.user))
        self.assertEqual(coach.summary_of(self.user).upto, 0)

    def test_expiry_duplicate_and_private_edits(self):
        today = coach.today_of(self.user)
        payload = dict(text='Без рыбы', kind='food', until=str(today))
        res = self.client.post(URL, payload, format='json')
        self.assertEqual(res.status_code, 201)
        row = self.user.ai_memory.get()
        self.assertIn(row.text, context.build(self.user, today)['text'])
        self.assertNotIn(row.text, context.build(
            self.user, today + timedelta(days=1))['text'])
        self.assertEqual(self.client.post(
            URL, payload, format='json').status_code, 400)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.patch(
            f'{URL}{row.pk}/', payload, format='json').status_code, 404)

    def test_opt_out_and_conflict(self):
        self.client.patch(URL, {'suggest_memory': False}, format='json')
        self.assertFalse(coach.suggestions(self.user, ['Факт'], DAY))
        row = self.user.ai_memory.create(text='Старое')
        self.assertEqual(self.client.patch(
            f'{URL}{row.pk}/', dict(previous='Другой текст',
                                    text='Новое', kind='food'),
            format='json').status_code, 409)

    def test_edit_manual_preserves_summary_and_others(self):
        summary = coach.summary_of(self.user)
        summary.text = 'Совет на неделю'
        summary.save()
        self.user.ai_memory.create(text='Цель')
        body = dict(text='По утрам', kind='routine')
        self.client.post(URL, body, format='json')
        row = self.user.ai_memory.get(source='manual')
        url = f'{URL}{row.pk}/'
        res = self.client.patch(
            url, dict(body, text='По вечерам'), format='json')
        self.assertEqual(res.data['summary'], summary.text)
        self.client.delete(url)
        self.assertEqual(self.user.ai_memory.get().text, 'Цель')
        self.assertEqual(self.client.get(URL).data['summary'], summary.text)
