from datetime import timedelta
from types import SimpleNamespace

from rest_framework.test import APITestCase

from programs.models import OwnWorkout
from programs.progress import catalog, normalized, progress
from programs.running_results import running
from programs.tests import START, make


class ProgressTests(APITestCase):
    def test_running(self):
        def read(text, run=True, exercises=None):
            entry = SimpleNamespace(result=text, exercises=exercises)
            return running(entry, run, 60)
        self.assertEqual(read(' 5,25 км'), (5250, 3600))
        self.assertEqual(read('8 км за 45:10'), (8000, 2710))
        self.assertEqual(read(''), (None, 3600))
        self.assertEqual(read('5×400 м по 1:35'), (2000, 475))
        self.assertEqual(read('5×400 м'), (2000, None))
        self.assertEqual(read('4x1 km по 4:30'), (4000, 1080))
        self.assertEqual(read('4 х 800 м за 14:00'), (3200, 840))
        self.assertEqual(read('Бег 2 км + гребля 500 м', False),
                         (2000, None))
        self.assertEqual(read('Бег 2 км за 10:00; вело 8 км; '
                              'бег 1 км за 5:30', False), (3000, 930))
        self.assertEqual(read('5×400 м + отдых 2 мин'), (2000, None))
        self.assertEqual(read('1 км за 5:00 + 500 м'), (1500, None))
        for text in ('5 км/ч', '0 км', '10', 'план 8 км'):
            self.assertEqual(read(text), (None, None))
        sets = [dict(unit='м', name=n, sets=[{'value': 400}] * 5)
                for n in ('Бег', 'Гребля')]
        self.assertEqual(read('', False, sets), (2000, None))
        self.assertEqual(read('Бег 2 км', False, sets), (2000, None))
        self.assertEqual(read('500 м', False), (None, None))

    def test_catalog(self):
        names = catalog()
        for word in ['BSq', 'ПСШС', 'Back squad', 'Присед на спине',
                     'Приседания со штангой', 'back-squat']:
            self.assertEqual(names[normalized(word)],
                             'Присед со штангой на спине')
        self.assertNotEqual(names[normalized('FSQ')], names['bsq'])

    def test_scope(self):
        user = make('runner')
        for who, done, days in [(user, True, 0), (user, False, 0),
                                (make('another'), True, 0),
                                (user, True, 1), (user, True, -57)]:
            OwnWorkout.objects.create(
                user=who, done=done, done_on=START + timedelta(days=days),
                kind='run', result='5 км', minutes=30, exercises=[
                    {'unit': unit, 'name': 'Test', 'question': 'private',
                     'sets': [{'kg': 30, 'value': 10}]}
                    for unit in ['повт', 'м', 'сек']])
        rows = progress(user, START, None)['rows']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['meters'], 5000)
        self.assertEqual(rows[0]['lifts'], [
            {'name': 'Test', 'sets': [{'kg': 30, 'reps': 10}]}])
        self.assertFalse(progress(user, START, 'hyrox')['rows'])
