from unittest.mock import patch

from django.test import override_settings
from rest_framework.test import APITestCase

from aicoach import coach, context, links, morning
from aicoach.tests import diary, make_user
from checkins.models import DailyCheckin, WhoopNight
from programs.models import WhoopLink

URL = '/api/ai/links/'


@override_settings(AI_PROVIDER='fake', AI_TRAINING=True, AI_BETA_USERS='')
class LinksTests(APITestCase):
    def setUp(self):
        self.user = make_user('fox_links')
        self.client.force_authenticate(self.user)
        self.today = coach.today_of(self.user)

    def test_device_free(self):
        for i in range(1, 21):
            day = self.today - links.DAY * i
            diary(self.user, day)
            DailyCheckin.objects.create(user=self.user, date=day, stress=2,
                                        sleep=2 + 2 * (i % 2), wellbeing=4,
                                        hunger=4 - 2 * (i % 2))
        data = self.client.get(URL + '?period=90').json()['items']
        self.assertEqual(len(data), 10)
        self.assertEqual(data[1]['counts'], [10, 10])
        self.assertEqual(data[1]['labels'][0], 'Сон 1–3 из 5')
        self.assertFalse(data[5]['ready'])
        for index in (5, 6, 9):
            self.assertFalse(data[index]['available'])
        self.assertTrue(data[4]['available'])
        self.assertIn('оценкой сна', data[1]['body'])
        self.assertNotIn('часов', data[1]['body'])
        card = morning.snapshot(self.user, self.today,
                                context.build(self.user, self.today))
        self.assertIn('Сон и голод', card['insight'])
        prefs = context.prefs_of(self.user)
        prefs.use_diary = False
        prefs.save()
        self.assertFalse(links.highlight(self.user, self.today))

    def test_device(self):
        prefs = context.prefs_of(self.user)
        prefs.use_devices = True
        prefs.save()
        WhoopLink.objects.create(user=self.user, member=22)
        now = morning.local_now(self.user).replace(hour=10)
        for i in range(1, 11):
            diary(self.user, self.today - links.DAY * i)
            WhoopNight.objects.create(user=self.user, sleep_id=str(i),
                                      wake=now - links.DAY * i,
                                      minutes=400 + 60 * (i % 2))
        food = self.client.get(URL).json()['items'][0]
        self.assertEqual(food['counts'], [5, 5])
        self.assertTrue(food['ready'])
        self.assertFalse(links.highlight(self.user, self.today))

    def test_chat(self):
        self.assertEqual(self.client.get(URL + '?period=7').status_code, 400)
        with patch('aicoach.coach.complete',
                   return_value='{"text":"OK"}') as m:
            response = self.client.post('/api/ai/messages/', dict(
                intent='links', text='Обсудим', period=28, scope='food'),
                format='json')
            self.assertEqual(response.status_code, 201)
            self.assertIn('Сон и питание', m.call_args.args[2])

    def test_all(self):
        days = [self.today - links.DAY * i for i in range(29)]
        rows = {d: dict(sleep=400 + i % 2 * 60, stress=2 + i % 2 * 2,
                        trained=i % 2, protein=i % 2, late=i % 2,
                        carbs=i, balance=i % 2, food=1800 + i, hunger=2,
                        recovery=i, load=i, change=i / 100)
                for i, d in enumerate(days)}
        for spec in links.SPECS:
            item, _ = links.compare(rows, days[1:], spec)
            self.assertTrue(item['ready'])
            self.assertEqual(sum(item['counts']), 28)
        del rows[self.today]['recovery']
        item, _ = links.compare(rows, days[1:], links.SPECS[5])
        self.assertEqual(sum(item['counts']), 27)

    def test_copy(self):
        for spec in links.SPECS:
            key, _, _, field, _, _, _, unit = spec
            for delta in ('-1', '+1', '0'):
                text = links.personal(key, field, unit, delta, ['+1', '-1'])
                self.assertNotIn('группами', text)
                if unit == 'кг':
                    self.assertIn('за сутки', text)
                elif delta == '0':
                    self.assertIn('совпадают', text)
                else:
                    self.assertIn('чем', text)
        self.assertIn('меньше', links.personal(
            'food', 'sleep', 'ккал', '-200', []))
        self.assertIn('дольше', links.personal(
            'time', 'late', 'мин', '+20', []))
