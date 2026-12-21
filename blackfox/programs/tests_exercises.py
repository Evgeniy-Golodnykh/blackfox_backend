from rest_framework.test import APITestCase

from programs.exercises import attach_video, drop_video
from programs.models import (
    CoachExercise, ProgramAuthor, ProgramDay, TrainingProgram,
)
from programs.tests import make
from programs.tests_personal import coach

URL = '/api/coach/exercises/'
SQUAT = 'https://youtu.be/squat'
NEW = 'https://rutube.ru/video/abc/'


class TextTests(APITestCase):

    def test_attach_under_each_line_without_video(self):
        text = ('## Сила\n• Присед 5×5 70%\n• Жим 4×8\n'
                '• Присед со штангой 3×3\nhttps://youtu.be/other\n'
                'Присед — техника')
        self.assertEqual(attach_video(text, 'Присед', SQUAT), (
            '## Сила\n• Присед 5×5 70%\n' + SQUAT + '\n• Жим 4×8\n'
            '• Присед со штангой 3×3\nhttps://youtu.be/other\n'
            'Присед — техника'))
        # «Приседания» is another word; a note isn't an exercise.
        self.assertEqual(attach_video('• Приседания 20', 'Присед', SQUAT),
                         '• Приседания 20')

    def test_drop(self):
        self.assertEqual(
            drop_video(f'• Присед 5×5\n{SQUAT}\n• Жим — {SQUAT}', SQUAT),
            '• Присед 5×5\n• Жим')


class LibraryTests(APITestCase):

    def setUp(self):
        self.fox = coach('fox')
        self.wolf = coach('wolf')
        self.program = TrainingProgram.objects.get(slug='hyrox')
        ProgramAuthor.objects.create(program=self.program, user=self.fox)
        self.day = ProgramDay.objects.create(
            program=self.program, day=1, title='Ноги',
            base='• Присед 5×5\n• Бёрпи 15', hard='• Присед 5×3 85%')
        ProgramDay.objects.create(program=self.program, day=2, title='Бег',
                                  base='• Бег 5 км')
        self.client.force_authenticate(self.fox)

    def test_shared_catalog_and_fox(self):
        from unittest.mock import patch
        items = self.client.get(URL + '?catalog=1').json()
        self.assertEqual(len(items), len({r['key'] for r in items}))
        self.assertEqual(len(items), len({r['id'] for r in items}))
        self.assertIn(
            'ПСШС',
            next(r for r in items if r['key'] == 'back-squat')['aliases'],
        )
        self.assertFalse(self.client.get(URL).json())
        endpoint = URL + 'recognize/'
        with (
            patch('aicoach.providers.name', return_value='fake'),
            patch(
                'aicoach.coach.complete',
                return_value=(
                    '{"matches":[["back-squat","bad","https://bad"'
                    ']]}'
                ),
            ),
        ):
            result = self.client.post(
                endpoint, {'names': ['бэк сквот']}, format='json'
            )
            self.assertEqual(result.json(), {'matches': [['back-squat']]})
        self.client.force_authenticate(make('other_client'))
        self.assertEqual(
            self.client.post(
                endpoint, {'names': ['x']}, format='json'
            ).status_code,
            403,
        )

    def test_no_prefix_match(self):
        text = '• Тяга гантели 5×5\n• Тяга 3×4\n\nhttps://youtu.be/other'
        self.assertEqual(attach_video(text, 'Тяга', SQUAT), text)

    def test_add_counts_and_links_the_days(self):
        response = self.client.post(URL, {'name': 'Присед', 'video': SQUAT},
                                    format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['uses'], 1)
        self.day.refresh_from_db()
        self.assertEqual(self.day.base, f'• Присед 5×5\n{SQUAT}\n• Бёрпи 15')
        self.assertEqual(self.day.hard, f'• Присед 5×3 85%\n{SQUAT}')
        # Case doesn't make another one.
        again = self.client.post(URL, {'name': 'присед'}, format='json')
        self.assertEqual(again.status_code, 400)

        # A new video — in every day; none — out of them.
        pk = response.json()['id']
        changed = self.client.patch(f'{URL}{pk}/', {'video': NEW},
                                    format='json').json()
        self.assertEqual(changed['days_changed'], 1)
        self.day.refresh_from_db()
        self.assertIn(NEW, self.day.base)
        self.assertNotIn(SQUAT, self.day.hard)
        self.client.patch(f'{URL}{pk}/', {'video': ''}, format='json')
        self.day.refresh_from_db()
        self.assertEqual(self.day.base, '• Присед 5×5\n• Бёрпи 15')

    def test_only_the_owners_programs_and_library(self):
        other = TrainingProgram.objects.get(slug='running')
        ProgramDay.objects.create(program=other, day=1, title='x',
                                  base='• Бёрпи 10')
        self.client.post(URL, {'name': 'Бёрпи', 'video': SQUAT},
                         format='json')
        self.assertNotIn(SQUAT, ProgramDay.objects.get(program=other).base)
        self.client.force_authenticate(self.wolf)
        self.assertEqual(self.client.get(URL).json(), [])
        pk = CoachExercise.objects.get().pk
        self.assertEqual(self.client.patch(f'{URL}{pk}/', {'video': ''},
                                           format='json').status_code, 404)
        # Not for clients.
        self.client.force_authenticate(make('anna'))
        self.assertEqual(self.client.get(URL).status_code, 403)

    def test_many_at_once_after_an_upload(self):
        CoachExercise.objects.create(owner=self.fox, name='Бёрпи')
        rows = self.client.post(URL, {'exercises': [
            {'name': 'Присед', 'video': SQUAT},
            {'name': 'бёрпи', 'video': NEW},
            {'name': ''},
        ]}, format='json').json()
        self.assertEqual({(r['name'], r['video']) for r in rows},
                         {('Присед', SQUAT), ('Бёрпи', NEW)})
        self.assertEqual(CoachExercise.objects.count(), 2)


class CopyDayTests(APITestCase):

    def setUp(self):
        self.fox = coach('fox')
        self.program = TrainingProgram.objects.get(slug='hyrox')
        ProgramAuthor.objects.create(program=self.program, user=self.fox)
        ProgramDay.objects.create(program=self.program, day=1, title='Ноги',
                                  base='• Присед 5×5', easy='• Присед 3×5')
        ProgramDay.objects.create(program=self.program, day=8, title='Старое',
                                  base='• Бег')
        self.url = '/api/admin/programs/hyrox/days/1/copy/'
        self.client.force_authenticate(self.fox)

    def test_into_new_and_written_days(self):
        response = self.client.post(self.url, {'to': [8, 15, 1]},
                                    format='json')
        self.assertEqual(response.json(), {'created': 1, 'replaced': 1})
        for day in (8, 15):
            row = ProgramDay.objects.get(program=self.program, day=day)
            self.assertEqual((row.title, row.base, row.easy),
                             ('Ноги', '• Присед 5×5', '• Присед 3×5'))

    def test_checks(self):
        for to in ([], [0], ['x'], [800]):
            self.assertEqual(self.client.post(self.url, {'to': to},
                                              format='json').status_code, 400)
        self.client.force_authenticate(coach('wolf'))
        self.assertEqual(self.client.post(self.url, {'to': [2]},
                                          format='json').status_code, 403)
