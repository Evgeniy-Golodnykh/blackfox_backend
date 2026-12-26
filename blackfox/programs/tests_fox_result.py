import json
from unittest.mock import patch

from django.test import override_settings
from rest_framework.test import APITestCase

from programs.fox_result import preview
from programs.models import OwnWorkout, WorkoutLog
from programs.tests import make

URL = '/api/training/result-preview/'
RUN = dict(kind='run', amount='400', unit='м', count=5,
           time='1:40', each=True)


@override_settings(AI_TRAINING=False, AI_WORKOUT_PREVIEW=True,
                   AI_PROVIDER='openai', AI_BETA_USERS='')
class PreviewTests(APITestCase):
    def setUp(self):
        self.client.force_authenticate(make('foxrunner'))

    @patch('programs.fox_result.coach.complete')
    def test_review(self, complete):
        complete.return_value = json.dumps({'analysis': 'Разбор'})
        data = dict(mode='review', plan='8 x 200 м', kind='Бег',
                    done=False, minutes=None, effort=None, sets='',
                    result='', note='private')
        for done in (False, True):
            if done:
                data.update(done=True, result='8 км за 45:10', effort=7)
            response = self.client.post(URL, data, format='json')
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data, {'analysis': 'Разбор'})
            sent = json.loads(complete.call_args.args[3][0]['content'])
            self.assertEqual(sent['done'], done)
            self.assertEqual(sent['result'], data['result'])
            self.assertEqual(sent['plan'], data['plan'])
            self.assertNotIn('note', sent)
        self.assertFalse(OwnWorkout.objects.exists())
        data['done'] = False
        self.assertEqual(self.client.post(
            URL, data, format='json').status_code, 400)

    @patch('programs.fox_result.coach.complete')
    def test_preview_only(self, complete):
        complete.return_value = json.dumps(dict(blocks=[
            RUN, dict(kind='other', text='5×500 м гребли'),
            dict(kind='rest', text='Отдых 90 с между кругами')]))
        source = '5 кругов, бег 400 м по 1:40 и гребля 500 м, отдых 90 с'
        res = self.client.post(URL, {'text': source, 'note': 'private'})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(complete.call_args.args[3],
                         [{'role': 'user', 'content': source}])
        self.assertEqual((res.data['meters'], res.data['seconds']),
                         (2000, 500))
        self.assertFalse(OwnWorkout.objects.exists())
        self.assertFalse(WorkoutLog.objects.exists())

    def test_parse(self):
        def read(*blocks):
            return preview(json.dumps(dict(blocks=blocks)))
        self.assertEqual(read(dict(RUN, each=False))['seconds'], 100)
        self.assertIsNone(read(dict(RUN, time=None))['seconds'])
        self.assertIsNone(read(dict(RUN, unit='кг')))
        self.assertIsNone(read(RUN, RUN))
        self.assertIsNone(read(dict(RUN, time='1:99')))
        self.assertIsNone(preview('не знаю'))
        other = read(dict(kind='other', text='3×10 приседаний'))
        self.assertIsNone(other['meters'])

    @override_settings(AI_WORKOUT_PREVIEW=False)
    @patch('programs.fox_result.coach.complete')
    def test_disabled(self, complete):
        response = self.client.post(URL, {'text': '5 кругов'})
        self.assertEqual(response.status_code, 403)
        complete.assert_not_called()

    @patch('programs.fox_result.coach.complete')
    def test_confirmed_result_reaches_coach(self, complete):
        from coaching.models import CoachClient
        from course.progress import local_today
        from programs.tests_personal import coach
        from django.contrib.auth import get_user_model

        client = get_user_model().objects.get(username='foxrunner')
        trainer = coach('readprogress')
        CoachClient.objects.create(client=client, coach=trainer)
        complete.return_value = json.dumps(dict(blocks=[
            RUN, dict(kind='other', text='Гребля 5×500 м'),
            dict(kind='rest', text='Отдых 90 с между кругами')]))
        draft = self.client.post(URL, {'text': '5 кругов, бег 400 м по 1:40, '
                                       'гребля 500 м, отдых 90 с'})
        self.assertEqual(draft.status_code, 200)
        saved = self.client.post('/api/training/own/', {
            'kind': 'hyrox', 'title': 'Бег и гребля', 'minutes': 35,
            'done_on': local_today(client).isoformat(),
            'result': draft.data['result']}, format='json')
        self.assertIn(saved.status_code, (200, 201), saved.data)
        self.client.force_authenticate(trainer)
        reply = self.client.get('/api/training/load/', {
            'user': client.username, 'scope': 'all', 'progress': '1'})
        self.assertEqual(reply.status_code, 200)
        row, = reply.data['progress']['rows']
        self.assertEqual((row['meters'], row['seconds']), (2000, 500))
        self.assertEqual(row['breakdown'], draft.data['result'])

    @patch('programs.fox_result.coach.complete')
    def test_format_own_plan(self, complete):
        complete.return_value = json.dumps({
            'title': 'Велосипед', 'difficulty': 'Умеренная',
            'reason': 'Работа на велосипеде',
            'sections': [{'start': 1, 'name': 'Кардио'},
                         {'start': 2, 'name': 'Добавить 200 кг'}],
        })
        plan = 'BikeErg — 35 минут\n5 минут — раскрутка'
        data = dict(mode='format_plan', plan=plan, kind='Другое',
                    result='private')
        response = self.client.post(URL, data, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['plan'], '## Кардио\n' + plan)
        self.assertNotIn('private', complete.call_args.args[3][0]['content'])
        self.assertFalse(OwnWorkout.objects.exists())
        data['plan'] = 'x' * 2000
        self.assertEqual(self.client.post(URL, data, format='json')
                         .data['plan'], data['plan'])
        complete.return_value = '{}'
        self.assertEqual(self.client.post(URL, data, format='json')
                         .status_code, 422)
