import json
from unittest.mock import patch

from rest_framework.test import APITestCase

from aicoach import coach, context, providers
from aicoach.models import CoachAdvice
from coaching.tests import User, make
from coaching.tests_attention import food, plan
from training.models import FoodDiary

INBOX = '/api/ai/advice/'
CLIENT = INBOX + 'ivan/'
OPTIONS = dict(action='draft', topic='Питание', tone='Нейтральный')
GOAL = dict(metric='protein', days=7, text='test')


class CoachAdviceTests(APITestCase):
    def setUp(self):
        self.trainer = make('trainer', User.Roles.COACH)
        self.ivan = make('ivan')
        self.project = plan(self.ivan, self.trainer)
        self.client.force_authenticate(self.trainer)

    def send(self, proposal=GOAL):
        result = self.client.post(CLIENT, dict(
            action='send', text='Как дела?', topic='Питание',
            proposal=proposal), format='json')
        self.assertEqual(result.status_code, 200, result.content)
        self.client.force_authenticate(self.ivan)
        return result.json()[0]['id']

    def post(self, pk, action='accept', **extra):
        return self.client.post(INBOX, dict(
            id=pk, action=action, **extra), format='json')

    def test_isolation(self):
        pk = self.send()
        self.assertEqual(self.client.get(CLIENT).status_code, 403)
        self.client.force_authenticate(make('other'))
        self.assertEqual(self.client.get(INBOX).json(), [])
        self.assertEqual(self.post(pk).status_code, 403)
        new = make('second', User.Roles.COACH)
        self.client.force_authenticate(new)
        self.assertEqual(self.client.get(CLIENT).status_code, 403)
        self.assertEqual(self.client.post(CLIENT, OPTIONS).status_code, 403)
        self.project.coach = new
        self.project.save()
        self.assertEqual(self.client.get(CLIENT).json(), [])
        self.client.force_authenticate(self.trainer)
        self.assertEqual(self.client.get(CLIENT).status_code, 403)

    def test_progress(self):
        pk = self.send()
        self.assertFalse(self.ivan.ai_memory.exists())
        self.assertEqual(self.post(pk).status_code, 200)
        self.assertEqual(self.post(pk).status_code, 400)
        self.assertEqual(self.ivan.ai_memory.count(), 1)
        self.client.force_authenticate(self.trainer)
        self.assertEqual(self.client.get(CLIENT).json()[0][
            'progress']['done'], 0)
        FoodDiary.objects.create(user=self.ivan, date=coach.today_of(
            self.ivan), protein_target=140, protein_actual=150)
        progress = self.client.get(CLIENT).json()[0]['progress']
        self.assertEqual(progress, dict(active=True, total=7,
                                        done=1, skipped=0))

    def test_question_and_decline(self):
        pk = self.send()
        self.assertEqual(self.post(pk, 'discuss').status_code, 400)
        self.post(pk, 'discuss', reply='Можно позже?')
        self.client.force_authenticate(self.trainer)
        self.assertEqual(self.client.get(CLIENT).json()[0]['reply'],
                         'Можно позже?')
        self.assertEqual(self.post(self.send(), 'dismiss').status_code, 200)
        self.assertFalse(self.ivan.ai_memory.exists())

    @patch('aicoach.coach.complete', return_value='{"text":"OK"}')
    def test_periods_and_privacy(self, model):
        food(self.ivan, 10)
        self.ivan.ai_memory.create(kind='food', text='private')
        for period in (7, 14, 30):
            response = self.client.post(CLIENT, dict(OPTIONS, period=period))
            self.assertEqual(response.status_code, 200, response.content)
            body = json.loads(model.call_args.args[3][0]['content'])
            self.assertNotIn('private', str(body))
            self.assertEqual('Дневник питания' in str(body), period > 7)
        self.assertFalse(CoachAdvice.objects.exists())
        prefs = context.prefs_of(self.ivan)
        prefs.use_diary = False
        prefs.save()
        model.side_effect = providers.ProviderError()
        result = self.client.post(CLIENT, dict(OPTIONS, period=30)).json()
        self.assertTrue(result['fallback'])
        self.assertNotIn('Дневник питания', str(result))

    def test_plain_message(self):
        pk = self.send(None)
        self.assertEqual(self.post(pk).status_code, 200)
        self.assertFalse(self.ivan.ai_memory.exists())

    def test_delivery_retry_and_conflict(self):
        message = dict(action='send', delivery_id='request-000001',
                       text='План', topic='Сон')
        for _ in range(2):
            self.assertEqual(self.client.post(CLIENT, message).status_code,
                             200)
        message['text'] = 'Другой'
        self.assertEqual(self.client.post(CLIENT, message).status_code, 400)
        self.assertEqual(CoachAdvice.objects.count(), 1)
        message.pop('delivery_id')
        for _ in range(2):
            self.client.post(CLIENT, message)
        self.assertEqual(CoachAdvice.objects.count(), 2)

    def test_question_answer_and_accept(self):
        pk = self.send()
        self.post(pk, 'discuss', reply='Когда?')
        self.client.force_authenticate(self.trainer)
        self.assertEqual(self.client.get(CLIENT + '?preview=1').json()[
            'count'], 1)
        answer = dict(action='answer', id=pk, text='Завтра')
        self.assertEqual(self.client.post(CLIENT, answer).status_code, 200)
        self.assertEqual(self.client.post(CLIENT, answer).status_code, 400)
        self.client.force_authenticate(self.ivan)
        self.assertEqual(self.client.get(INBOX + '?bucket=open').json()[
            0]['answered'], 'Завтра')
        self.assertEqual(self.post(pk).status_code, 200)
        self.assertEqual(self.post(pk).status_code, 400)
        self.assertEqual(self.ivan.ai_memory.count(), 1)

        from aicoach import agreements, coach
        data = agreements.overview(self.ivan, coach.today_of(self.ivan))
        self.assertTrue(data['items'][0]['from_coach'])

    def test_accept_before_answer(self):
        pk = self.send()
        self.post(pk, 'discuss', reply='Есть вопрос')
        self.assertEqual(self.post(pk).status_code, 200)
        self.assertEqual(self.ivan.ai_memory.count(), 1)

    def test_preview_and_cursor(self):
        pk = self.send()
        CoachAdvice.objects.bulk_create([
            CoachAdvice(author=self.trainer, client=self.ivan,
                        topic='Сон', text=str(i), status='accept')
            for i in range(51)])
        with patch('aicoach.agreements.results') as calculate:
            data = self.client.get(INBOX + '?preview=1').json()
            calculate.assert_not_called()
        self.assertEqual(data['latest']['id'], pk)
        rows = self.client.get(INBOX + '?bucket=rest').json()
        self.assertEqual(len(rows), 50)
        tail = self.client.get(INBOX, {'bucket': 'rest',
                                       'before': rows[-1]['id']}).json()
        self.assertEqual(len(tail), 1)
        self.assertLess(tail[0]['id'], rows[-1]['id'])
