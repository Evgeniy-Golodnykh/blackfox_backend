from rest_framework.test import APITestCase
from programs.tests_personal import coach
from programs.tests import make
from programs.models import Movement
from programs.exercises import shortlist


class LibraryTests(APITestCase):
    def setUp(self):
        self.client.force_authenticate(coach('library'))
        self.url = '/api/coach/exercises/'

    def page(self, **kw):
        return self.client.get(self.url, dict(catalog='page', **kw)).json()

    def test_pages(self):
        a = self.page()
        b = self.page(offset=30)
        self.assertEqual(a['total'], Movement.objects.count())
        self.assertGreater(a['total'], 1500)
        self.assertEqual(len(a['items']), 30)
        self.assertTrue({x['id'] for x in a['items']}.isdisjoint(
            {x['id'] for x in b['items']}))
        self.assertEqual(self.page(video='novideo')['count'], a['missing'])
        self.assertEqual(a['items'][0]['videoSource'], 'BFN')
        self.assertEqual(self.page(q='псшс')['items'][0]['key'], 'back-squat')
        self.assertIn('back-squat', shortlist(['бэк сквот']))
        self.assertLessEqual(len(shortlist(['ряды'] * 40)), 210)

    def test_filters(self):
        entries = self.page(equipment='Кольца', movement='Тяги',
                            source='Functional Bodybuilding')
        self.assertGreater(entries['count'], 0)
        for x in entries['items']:
            self.assertEqual(x['videoSource'], 'Functional Bodybuilding')
            self.assertIn('Кольца', x['equipment'])
            self.assertEqual(x['movement'], 'Тяги')
        self.client.force_authenticate(make('athlete'))
        res = self.client.get(self.url, {'catalog': 'page'})
        self.assertEqual(res.status_code, 403)

    def test_changes(self):
        Movement.objects.filter(key='back-squat').update(name='Изменено')
        self.assertEqual(self.page()['items'][0]['name'], 'Изменено')

    def test_seed_invariants(self):
        from collections import Counter
        from pathlib import Path
        import json
        import re
        path = Path(__file__).with_name('movements.json')
        old = json.loads(path.read_text())
        rows = list(Movement.objects.all())
        by_key = {m.key: m for m in rows}
        for x in old:
            if x['key'] == 'snatch-pull':
                self.assertEqual(x['name'], by_key['snatch-dl'].name)
                continue
            row = by_key[x['key']]
            self.assertEqual((row.id, row.video), (x['id'], x['video']))
            self.assertIn(x['name'], [row.name, *row.aliases])
        self.assertFalse(any(x.muscles for x in rows))
        merged = self.page(q='Dumbbell Glute Bridge Floor Press')
        self.assertEqual(merged['items'][0]['key'],
                         'glute-bridge-dumbbell-floor-press')
        self.assertNotIn('fbb-db-glute-bridge-floor-press', by_key)
        self.assertEqual(merged['items'][0]['videoSource'], 'BFN')
        self.assertNotIn('Snatch Pull', by_key['snatch-dl'].aliases)
        videos = Counter(m.video[-11:] for m in rows if m.video)
        self.assertEqual(max(videos.values()), 1)
        seen = {}
        for row in rows:
            for title in [row.name, *row.aliases]:
                title = title.lower().replace('ё', 'е')
                name = re.sub('[-–— ]+', ' ', title).strip()
                if row.position >= len(old) - 1:
                    self.assertIn(seen.get(name), (None, row.pk), title)
                seen[name] = row.pk


class PublishingTests(APITestCase):
    def test_only_explicit_admin_exercises_are_shared(self):
        admin = make('author')
        admin.role = 'admin'
        admin.save()
        trainer = coach('staff')
        url = '/api/coach/exercises/'
        payload = dict(name='Squat BFN', video='https://example.com/squat',
                       published_bfn=True)
        self.client.force_authenticate(trainer)
        self.assertEqual(self.client.post(
            url, payload, format='json').status_code, 400)
        self.client.force_authenticate(admin)
        admin.exercises.create(name='Draft', video='https://example.com/draft')
        result = self.client.post(url, payload, format='json')
        self.assertEqual(result.status_code, 201)
        self.client.force_authenticate(trainer)
        rows = self.client.get(url, dict(catalog='1')).json()
        self.assertEqual(rows[0]['video'], payload['video'])
        self.assertNotIn('Draft', [r['name'] for r in rows])
        self.assertIn(rows[0]['key'], shortlist(['Squat BFN'], trainer))
        self.assertEqual(self.client.patch(
            f"{url}{result.data['id']}/", {'published_bfn': False},
            format='json').status_code, 404)
