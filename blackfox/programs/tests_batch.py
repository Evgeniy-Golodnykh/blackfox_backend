from datetime import timedelta
from unittest.mock import patch

from programs.models import ProgramDay, WorkoutLog
from programs.tests import make
from programs.tests_personal import PersonalCase, URL

API = '/api/coach/batches/'


class BatchTests(PersonalCase):
    def setUp(self):
        super().setUp()
        self.a = self.create()['slug']
        self.bob = make('bob')
        self.b = self.client.post(URL, {
            'email': self.bob.email, 'title': 'Бег',
            'starts_on': self.today.isoformat()
        }, format='json').json()['slug']
        self.stack.enter_context(patch(
            'programs.batch.local_today', return_value=self.today))
        self.targets = [dict(slug=s, date=self.today.isoformat())
                        for s in (self.a, self.b)]
        self.payload = dict(targets=self.targets, token='test',
                            workout=dict(title='Бег', base='30 минут'))

    def post(self):
        return self.client.post(API, self.payload, format='json')

    def test_preview_and_race(self):
        result = self.client.post(API, dict(targets=self.targets),
                                  format='json').json()
        self.assertEqual([t['day'] for t in result['targets']], [3, 1])
        self.write_days(self.b, 1)
        self.assertEqual(self.post().status_code, 409)
        self.assertFalse(ProgramDay.objects.filter(
            program__slug=self.a).exists())
        self.targets[1]['date'] = (self.today + timedelta(days=1)).isoformat()
        self.assertEqual(self.post().status_code, 201)

    def test_retry_and_cancel(self):
        self.payload['notify'] = True
        with patch('programs.batch.send_in_background') as send:
            with self.captureOnCommitCallbacks(execute=True):
                first = self.post().json()
                self.assertEqual(self.post().json(), first)
            self.assertEqual(send.call_count, 2)
        url = f"{API}{first['id']}/cancel/"
        day = ProgramDay.objects.get(program__slug=self.a)
        WorkoutLog.objects.create(user=self.anna, day=day, done_on=self.today)
        self.as_(self.wolf)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.as_(self.fox)
        result = self.client.post(url).json()
        self.assertEqual([t['removed'] for t in result['targets']],
                         [False, True])
        self.assertEqual(self.client.post(url).json(), result)
        self.assertTrue(WorkoutLog.objects.filter(day=day).exists())
        self.assertFalse(ProgramDay.objects.filter(
            program__slug=self.b).exists())

    def test_permissions_and_duplicates(self):
        self.as_(self.wolf)
        self.assertEqual(self.post().status_code, 400)
        self.as_(self.fox)
        self.targets.append(self.targets[0])
        self.assertEqual(self.post().status_code, 400)

    def test_protect_edited_and_discussed(self):
        from programs.models import WorkoutComment
        batch = self.post().json()
        a, b = [ProgramDay.objects.get(pk=t['id']) for t in batch['targets']]
        a.easy = 'Ходьба'
        a.save()
        WorkoutComment.objects.create(day=b, author=self.bob, text='Ок')
        response = self.client.post(f"{API}{batch['id']}/cancel/").json()
        self.assertFalse(any(t['removed'] for t in response['targets']))

    def test_block_other_calendar_and_paused(self):
        from programs.models import (
            PersonalProgram, ProgramEnrollment, TrainingProgram,
        )
        other = TrainingProgram.objects.create(slug='club', is_group=True)
        ProgramEnrollment.objects.create(program=other, user=self.bob,
                                         started_on=self.today)
        ProgramDay.objects.create(program=other, day=1, title='Бег', base='30')
        PersonalProgram.objects.filter(program__slug=self.a).update(
            status='paused')
        preview = self.client.post(API, dict(targets=self.targets),
                                   format='json').json()
        self.assertEqual([t['error'] for t in preview['targets']],
                         ['Нет активного доступа', 'Дата занята'])
        self.assertEqual(self.post().status_code, 409)

    def test_expired_term_and_own_workout(self):
        from programs.models import OwnWorkout, PersonalProgram
        OwnWorkout.objects.create(user=self.bob, done_on=self.today)
        PersonalProgram.objects.filter(program__slug=self.a).update(
            access_until=self.today - timedelta(days=1), auto_close=True)
        preview = self.client.post(API, dict(targets=self.targets),
                                   format='json').json()
        self.assertEqual([t['error'] for t in preview['targets']],
                         ['После окончания программы', 'Дата занята'])
        self.assertEqual(self.post().status_code, 409)
