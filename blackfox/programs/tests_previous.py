from datetime import date, timedelta

from rest_framework.test import APITestCase

from coaching.models import CoachClient
from programs.models import OwnWorkout, ProgramDay, TrainingProgram, WorkoutLog
from programs.tests import make


class PreviousTests(APITestCase):
    def setUp(self):
        self.user = make('lifter')
        self.client.force_authenticate(self.user)
        self.when = date(2024, 3, 10)
        self.query = dict(date=self.when, program='test-112', day=3)
        self.row = dict(name='Back squat', unit='повт', question='secret',
                        sets=[dict(kg=75, value=5, rpe=7)])

    def test_program_and_own(self):
        p = TrainingProgram.objects.create(slug='test-112', title='Squats')
        for n in (1, 2):
            day = ProgramDay.objects.create(program=p, day=n, title='A',
                                            base='3x5')
            WorkoutLog.objects.create(user=self.user, day=day,
                                      done_on=self.when - timedelta(3 - n),
                                      exercises=[self.row])
        for user, done, offset in [(make('stranger'), True, 0),
                                   (self.user, False, 0),
                                   (self.user, True, 1)]:
            OwnWorkout.objects.create(user=user, done=done, kind='strength',
                                      done_on=self.when + timedelta(offset),
                                      exercises=[self.row])
        url = '/api/training/previous/'
        body = self.client.get(url, self.query).json()
        self.assertEqual(body['best'][0]['kg'], 75)
        rows = body['items']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['source'], 'Squats')
        self.assertEqual(rows[0]['date'], '2024-03-09')
        self.assertNotIn('question', rows[0])
        own = OwnWorkout.objects.create(
            user=self.user, kind='strength', done=True, title='My gym',
            done_on=self.when, exercises=[self.row])
        rows = self.client.get(url, self.query).json()['items']
        self.assertEqual(rows[0]['source'], 'My gym')
        self.query.update(program='@own', day=own.pk)
        rows = self.client.get(url, self.query).json()['items']
        self.assertEqual(rows[0]['source'], 'Squats')

    def test_auth(self):
        self.client.force_authenticate(None)
        self.assertIn(self.client.get('/api/training/previous/',
                                      self.query).status_code, [401, 403])

    def test_same_day_and_coach(self):
        own = [OwnWorkout.objects.create(
            user=self.user, done=True, done_on=self.when, title=label,
            kind='strength', exercises=[self.row])
            for label in ('morning', 'noon', 'evening')]
        url = '/api/training/previous/'
        self.query.update(program='@own', day=own[1].pk, user='lifter')
        coach = make('trainer')
        coach.role = coach.Roles.COACH
        coach.save()
        self.client.force_authenticate(coach)
        self.assertEqual(self.client.get(url, self.query).status_code, 403)
        CoachClient.objects.create(coach=coach, client=self.user)
        data = self.client.get(url, self.query).json()
        self.assertEqual(data['items'][0]['source'], 'morning')

    def test_program_excludes_itself(self):
        p = TrainingProgram.objects.create(slug='test-112', title='Squats')
        day = ProgramDay.objects.create(program=p, day=3, title='A',
                                        base='3x5')
        WorkoutLog.objects.create(user=self.user, day=day,
                                  done_on=self.when, exercises=[self.row])
        url = '/api/training/previous/'
        self.assertFalse(self.client.get(url, self.query).json()['items'])
        self.query['program'] = 'another-plan'
        self.assertEqual(len(self.client.get(url, self.query).json()['items']),
                         1)
