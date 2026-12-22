from unittest.mock import patch

from rest_framework.test import APITestCase

from programs.models import CoachDuties, ProgramEnrollment, TrainingProgram
from programs.tests import User, make


class GroupTests(APITestCase):
    def setUp(self):
        self.coach = make('trainer')
        self.coach.role = User.Roles.COACH
        self.coach.save()
        CoachDuties.objects.create(user=self.coach, programs=True)
        self.client.force_authenticate(self.coach)
        self.a, self.b = make('first'), make('second')
        self.ids = [self.a.pk, self.b.pk]
        self.data = dict(title='Сила', members=self.ids, initial_days=[
            dict(day=1, title='Ноги', base='Приседания 4×8')])

    def post(self, data):
        with patch('programs.groups.coached_ids', return_value=self.ids):
            return self.client.post('/api/coach/groups/', data, format='json')

    def test_closed_group(self):
        response = self.post(self.data)
        self.assertEqual(response.status_code, 201, response.data)
        slug = response.data['slug']
        rows = ProgramEnrollment.objects.filter(program__slug=slug)
        self.assertEqual(rows.count(), 2)
        self.assertEqual(rows.first().program.days.count(), 1)
        self.assertEqual(self.client.patch(
            f'/api/admin/programs/{slug}/', {'is_published': True},
            format='json').status_code, 400)
        self.client.force_authenticate(self.a)
        self.assertIn(slug, str(self.client.get('/api/programs/').data))
        self.assertNotIn(slug, str(self.client.get(
            '/api/programs/catalog/').data))
        self.client.force_authenticate(make('outsider'))
        self.assertEqual(self.client.post(
            f'/api/programs/{slug}/start/').status_code, 404)

    def test_coach_needs_program_access(self):
        CoachDuties.objects.filter(user=self.coach).update(programs=False)
        self.assertEqual(self.post(self.data).status_code, 403)

    def test_invalid_groups(self):
        for ids in [[self.a.pk], self.ids[:1] * 2, [self.a.pk, 99999]]:
            self.assertEqual(self.post(dict(self.data, members=ids))
                             .status_code, 400)
        self.assertEqual(self.post(dict(self.data, initial_days=[]))
                         .status_code, 400)
        self.assertFalse(TrainingProgram.objects.filter(
            is_group=True).exists())

    def test_shop(self):
        self.coach.role = User.Roles.ADMIN
        self.coach.save()
        for kind in ['once', 'subscription']:
            data = dict(self.data, kind=kind, sport='functional', weeks=1,
                        starts_on='2026-12-21', publish=True)
            r = self.client.post('/api/admin/programs/', data, format='json')
            self.assertEqual(r.status_code, 201, r.data)
            self.assertTrue(r.data['is_published'])
            self.assertEqual(len(r.data['days']), 1)

    def test_coach_publication(self):
        admin = make('reviewer')
        admin.role = User.Roles.ADMIN
        admin.save()
        for kind in ['once', 'subscription']:
            data = dict(self.data, kind=kind, sport='functional',
                        starts_on='2026-12-21', publish=True)
            if kind == 'once':
                data['weeks'] = 1
            res = self.client.post('/api/admin/programs/', data, format='json')
            self.assertEqual(res.status_code, 201, res.data)
            self.assertFalse(res.data['is_published'])
            url = '/api/admin/programs/' + res.data['slug'] + '/'
            self.assertEqual(self.client.post(url + 'review/', {
                'action': 'submit'}, format='json').status_code, 200)
            flag = {'is_published': True}
            self.assertEqual(self.client.patch(
                url, flag, format='json').status_code, 400)
            self.client.force_authenticate(admin)
            self.assertEqual(self.client.post(url + 'review/', {
                'action': 'approve'}, format='json').status_code, 200)
            self.client.force_authenticate(self.coach)
            result = self.client.patch(url, flag, format='json')
            self.assertEqual(result.status_code, 200, result.data)
            self.assertTrue(result.data['is_published'])

    def test_append_week_checks_roster_and_conflicts(self):
        response = self.post(self.data)
        slug = response.data['slug']
        url = f'/api/admin/programs/{slug}/import/'
        roster = list(ProgramEnrollment.objects.filter(
            program__slug=slug).values_list('pk', flat=True))
        payload = dict(append_week=True,
                       origin=str(response.data['starts_on']),
                       members=sorted(roster), days=[
                           dict(day=8, title='Бег', base='5 км')])
        for change in [dict(members=[]), dict(origin=None),
                       dict(replace=True)]:
            self.assertEqual(self.client.post(
                url, dict(payload, **change), format='json').status_code, 409)
        for code in (200, 409):
            res = self.client.post(url, payload, format='json')
            self.assertEqual(res.status_code, code, res.data)

    def test_roster(self):
        from datetime import timedelta

        from course.progress import local_today
        from programs.models import WorkoutLog

        today = local_today(self.coach)
        data = dict(self.data, starts_on=str(today - timedelta(days=2)),
                    initial_days=[dict(day=n, title='Зал', base='Жим')
                                  for n in (1, 3, 4)])
        slug = self.post(data).data['slug']
        url = f'/api/coach/groups/{slug}/members/'
        group = TrainingProgram.objects.get(slug=slug)
        log = WorkoutLog.objects.create(user=self.a, done_on=today,
                                        day=group.days.get(day=3))
        rows = self.client.get(url).data
        self.assertEqual([(x['done'], x['planned']) for x in rows],
                         [(1, 2), (0, 2)])
        self.client.force_authenticate(self.b)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_authenticate(self.coach)
        change = dict(action='remove', user=self.a.pk)
        self.assertEqual(len(self.client.post(url, change).data), 1)
        self.assertTrue(WorkoutLog.objects.filter(pk=log.pk).exists())
        self.client.force_authenticate(self.a)
        self.assertEqual(self.client.get(f'/api/programs/{slug}/').status_code,
                         404)
        self.client.force_authenticate(self.coach)
        change['action'] = 'add'
        with patch('programs.groups.coached_ids', return_value=[]):
            self.assertEqual(self.client.post(url, change).status_code, 404)
        with patch('programs.groups.coached_ids', return_value=self.ids):
            rows = self.client.post(url, change).data
            self.assertEqual(rows[0]['planned'], 1)
            self.assertEqual(len(self.client.post(url, change).data), 2)
