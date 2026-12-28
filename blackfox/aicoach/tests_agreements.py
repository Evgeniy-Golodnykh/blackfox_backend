from datetime import date, timedelta
from unittest.mock import patch

from rest_framework.test import APITestCase

from aicoach import agreements, context
from aicoach.tests import make_user, diary
from checkins.models import WeighIn
from programs.models import OwnWorkout

URL = '/api/ai/agreements/'
DAY = date(2026, 12, 21)


class Checks(APITestCase):
    def setUp(self):
        self.user = make_user('calendar')
        self.client.force_authenticate(self.user)
        clock = patch('aicoach.coach.today_of', return_value=DAY)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def send(self, action='create', **fields):
        return self.client.post(URL, dict(action=action, **fields),
                                format='json')

    def start(self, metric='manual', **args):
        data = dict(text='Прогулка', metric=metric, days=7)
        data.update(args)
        response = self.send(**data)
        self.assertEqual(response.status_code, 200, response.data)
        return next(g for g in response.data['items'] if g['metric'] == metric)

    def test_calendar(self):
        g = self.start(days=14, weekdays=True)
        self.assertEqual(len(g['days']), 10)
        values = dict(id=g['id'], date=str(DAY), status='done')
        for _ in range(2):
            row = self.send('mark', **values).data['items'][0]
            self.assertEqual(row['done'], 1)
        for offset in (-1, 1, 6, 15):
            values['date'] = str(DAY + timedelta(offset))
            self.assertEqual(self.send('mark', **values).status_code, 400)
        self.clock.return_value = DAY + timedelta(8)
        row = self.send('mark', id=g['id'], date=str(DAY),
                        status='skip').data['items'][0]
        self.assertEqual((row['done'], row['skipped']), (0, 1))
        self.assertEqual(row['days'][1]['status'], 'empty')
        self.client.force_authenticate(make_user('otherperson'))
        self.assertEqual(self.send('mark', **values).status_code, 404)
        self.assertFalse(self.client.get(URL).data['items'])

    def test_journal(self):
        WeighIn.objects.create(user=self.user, date=DAY, weight=81.8)
        diary(self.user, DAY, protein=130)
        self.assertEqual(self.start('protein')['done'], 1)
        g = self.start('weight')
        self.assertEqual(g['done'], 1)
        override = dict(id=g['id'], date=str(DAY))
        self.assertEqual(self.send('mark', status='skip', **override)
                         .data['items'][0]['done'], 0)
        self.assertEqual(self.send('mark', status='empty', **override)
                         .data['items'][0]['done'], 1)
        prefs = context.prefs_of(self.user)
        prefs.use_diary = False
        prefs.save()
        self.assertFalse(any(g['done'] for g in
                             self.client.get(URL).data['items']))

    def test_workouts(self):
        for _ in range(2):
            OwnWorkout.objects.create(user=self.user, done=True, done_on=DAY,
                                      minutes=20, effort=4, kind='run')
        self.assertEqual(self.start('workout')['done'], 1)
        self.assertEqual(self.start('sleep')['done'], 0)
        self.assertEqual(self.start('steps')['skipped'], 0)

    def test_devices(self):
        self.start('sleep')
        self.start('steps')
        prefs = context.prefs_of(self.user)
        prefs.use_devices = True
        prefs.save()
        with patch('aicoach.agreements.devices', return_value={
                'sleep': {DAY: '7 ч'}, 'steps': {DAY: '10100 шагов'}}):
            self.assertTrue(all(g['done'] for g in
                                self.client.get(URL).data['items']))

    def test_feedback_and_retry(self):
        g = self.start(days=1)
        data = dict(id=g['id'], feedback='easier', metric='manual',
                    days=5, text='5 минут ходьбы')
        self.assertEqual(self.send('finish', **data).status_code, 400)
        self.clock.return_value = DAY + timedelta(1)
        result = self.send('finish', **data)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(result.data['items']), 2)
        self.assertEqual(self.send('finish', **data).status_code, 400)
        lines = context.agreement_lines(self.user, self.clock.return_value)
        self.assertIn('Оценка: хочу проще', lines)
        self.assertEqual(self.user.ai_memory.count(), 2)

    def test_no_guessing(self):
        data = dict(text='Пройти 1000 шагов', metric='steps')
        self.assertEqual(agreements.offer(data)['metric'], 'manual')
        self.assertIsNone(agreements.offer({}))
