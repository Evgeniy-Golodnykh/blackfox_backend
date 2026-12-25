from datetime import timedelta
from unittest.mock import patch

from django.test import override_settings
from django.utils.timezone import now
from rest_framework.test import APITestCase

from coaching.models import CoachClient
from course.progress import local_today
from programs.models import (
    DeviceSession, OwnWorkout, ProgramDay, ProgramEnrollment,
    TrainingProgram, WhoopLink, WorkoutLog,
)
from programs.tests import make
from programs.tests_personal import coach
from programs.whoop import WhoopError, cipher

URL = '/api/integrations/whoop/workouts/'


@override_settings(WHOOP_CLIENT_ID='demo', WHOOP_CLIENT_SECRET='demo')
class ImportTests(APITestCase):
    def setUp(self):
        self.user = make('runner')
        self.client.force_authenticate(self.user)
        WhoopLink.objects.create(
            user=self.user, member=42, expires=now() + timedelta(days=1),
            tokens=cipher().encrypt(b'["access","refresh"]').decode())
        self.date = local_today(self.user) - timedelta(days=1)
        start = now().replace(hour=9, minute=0) - timedelta(days=1)
        self.row = dict(id='w', user_id=42, sport_name='running',
                        start=start.isoformat(), score_state='SCORED',
                        end=(start + timedelta(minutes=45)).isoformat(),
                        score=dict(distance_meter=8100, strain=13,
                                   zone_durations=dict(zone_one_milli=61500)))
        mock = patch('programs.whoop.remote')
        self.remote = mock.start()
        self.addCleanup(mock.stop)
        self.remote.return_value = dict(records=[self.row])

    def plan(self, title='Бег'):
        program = TrainingProgram.objects.get(slug='hyrox')
        ProgramEnrollment.objects.create(
            user=self.user, program=program, started_on=self.date,
            paid_until=self.date + timedelta(days=60))
        return ProgramDay.objects.create(
            program=program, day=1, title=title, base='x', minutes=45)

    def sync(self):
        return self.client.post(URL, {'action': 'sync'}, format='json')

    def test_exact(self):
        day = self.plan()
        self.sync()
        data = self.sync().json()
        self.assertFalse(data['entries'])
        self.assertFalse(WorkoutLog.objects.exists())
        row = data['pending'][0]
        data = self.client.post(URL, dict(id=row['id'], kind='plan',
                                          pk=day.pk, matches=row['matches']),
                                format='json').json()
        self.assertEqual(WorkoutLog.objects.get().day, day)
        self.assertFalse(OwnWorkout.objects.exists())
        self.assertEqual(data['entries'][0]['metrics']['z1'], 61.5)
        self.assertEqual(WorkoutLog.objects.get().actual_minutes, 45)

    def test_manual(self):
        own = OwnWorkout.objects.create(user=self.user, done=True,
                                        done_on=self.date, effort=9)
        row = self.sync().json()['pending'][0]
        body = dict(id=row['id'], matches=row['matches'],
                    kind='own', pk=own.pk)
        self.assertEqual(self.client.post(URL, body, format='json')
                         .status_code, 200)
        self.assertEqual(self.client.post(URL, body, format='json')
                         .status_code, 409)
        self.assertEqual(OwnWorkout.objects.get().effort, 9)

    def test_review(self):
        day = self.plan('Интервалы')
        row = self.sync().json()['pending'][0]
        self.assertFalse(WorkoutLog.objects.exists())
        body = dict(id=row['id'], matches=row['matches'],
                    kind='plan', pk=day.pk)
        self.client.post(URL, body, format='json')
        self.assertEqual(WorkoutLog.objects.get().day, day)

    def test_pages(self):
        self.remote.side_effect = [
            dict(records=[self.row], next_token='next'),
            dict(records=[self.row, dict(self.row, score_state='PENDING',
                                         id='unscored')])]
        self.sync()
        self.assertTrue(self.remote.call_args.args[1].startswith(
            '/developer/v2/activity/workout?'))
        self.assertIn('nextToken=next', self.remote.call_args.args[1])
        self.assertFalse(OwnWorkout.objects.exists())
        self.assertEqual(DeviceSession.objects.count(), 1)

    def test_failure(self):
        self.remote.side_effect = [
            dict(records=[self.row], next_token='next'),
            WhoopError('unavailable')]
        self.assertEqual(self.sync().status_code, 502)
        self.assertFalse(DeviceSession.objects.exists())

    def test_guard(self):
        self.remote.return_value = dict(records=[dict(self.row, user_id=43)])
        self.assertEqual(self.sync().status_code, 502)
        self.assertFalse(DeviceSession.objects.exists())

    def test_coach(self):
        row = self.sync().json()['pending'][0]
        self.client.post(URL, dict(id=row['id'], kind='separate',
                                   matches=row['matches']), format='json')
        trainer = coach('trainer')
        self.client.force_authenticate(trainer)
        url = URL + '?user=runner'
        self.assertEqual(self.client.get(url).status_code, 403)
        CoachClient.objects.create(coach=trainer, client=self.user)
        self.assertEqual(len(self.client.get(url).json()['entries']), 1)
        self.assertEqual(self.sync().status_code, 403)

    def test_overlap(self):
        self.remote.return_value = dict(records=[self.row,
                                                 dict(self.row, id='w2')])
        self.assertEqual(len(self.sync().json()['pending']), 2)
        self.assertFalse(OwnWorkout.objects.exists())

    def test_program_history(self):
        day = self.plan()
        log = WorkoutLog.objects.create(user=self.user, done_on=self.date,
                                        day=day, note='keep', effort=8)
        row = self.sync().json()['pending'][0]
        self.client.post(URL, dict(id=row['id'], matches=row['matches'],
                                   kind='log', pk=log.pk), format='json')
        history = self.client.get('/api/programs/hyrox/diary/').json()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]['note'], 'keep')
        self.assertEqual(history[0]['effort'], 8)
        self.assertEqual(history[0]['whoop']['metrics']['strain'], 13)

    def test_changed_matches(self):
        self.plan('Интервалы')
        row = self.sync().json()['pending'][0]
        OwnWorkout.objects.create(user=self.user, done=True,
                                  done_on=self.date)
        response = self.client.post(
            URL, dict(id=row['id'], matches=row['matches'], kind='separate'),
            format='json')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(OwnWorkout.objects.count(), 1)

    def test_expanded_history_is_not_limited_to_thirty(self):
        for i in range(32):
            start = now() - timedelta(days=i + 1)
            own = OwnWorkout.objects.create(user=self.user, done=True,
                                            done_on=start.date())
            DeviceSession.objects.create(
                user=self.user, source='whoop', external_id=str(i),
                started=start, ended=start + timedelta(minutes=45),
                kind='run', reviewed_at=now(), own=own)
        page = self.client.get(URL).json()
        self.assertEqual(page['total'], 32)
        self.assertEqual(len(page['entries']), 30)
        rows = self.client.get(URL + '?all=1').json()['entries']
        self.assertEqual(len(rows), 32)
        self.assertEqual(rows[:30], page['entries'])

    def test_device_then_manual_instead_of_exact_plan(self):
        path = '/api/integrations/workouts/'
        self.plan()
        self.sync()
        row = self.client.get(path).json()['pending'][0]
        detail = path + '?session=' + str(row['id'])
        old = self.client.get(detail).json()
        own = OwnWorkout.objects.create(user=self.user, done=True,
                                        done_on=self.date, effort=9,
                                        result='5x5', note='Keep')
        stale = dict(id=row['id'], matches=old['matches'],
                     kind='plan', pk=old['choices'][0][1])
        self.assertEqual(self.client.post(path, stale, format='json')
                         .status_code, 409)
        fresh = self.client.get(detail).json()
        self.assertEqual({k for k, _, _ in fresh['choices']},
                         {'plan', 'own'})
        body = dict(id=row['id'], kind='own', pk=own.pk,
                    matches=fresh['matches'])
        linked = self.client.post(path, body, format='json').json()
        self.assertFalse(linked['pending'])
        self.assertFalse(WorkoutLog.objects.exists())
        self.sync()
        self.assertEqual(OwnWorkout.objects.count(), 1)
        diary = self.client.get('/api/training/own/').json()[0]
        self.assertEqual(diary['sensors'][0]['source'], 'whoop')
        self.assertEqual(diary['result'], '5x5')
        self.assertEqual(diary['note'], 'Keep')
        self.assertEqual(diary['effort'], 9)
        detach = dict(kind='unlink', id=row['id'],
                      revision=linked['entries'][0]['revision'])
        result = self.client.post(path, detach, format='json').json()
        self.assertEqual(len(result['pending']), 1)
        self.assertFalse(result['entries'])
        self.assertTrue(OwnWorkout.objects.get().done)
        self.client.post(path, body, format='json')
        self.assertEqual(self.client.post(path, detach, format='json')
                         .status_code, 409)

    def test_two_sources_one_diary_entry(self):
        from programs.devices import ingest

        path = '/api/integrations/workouts/'
        self.sync()
        start = DeviceSession.objects.get().started
        ingest(self.user, 'garmin', dict(
            activityId=410, startTimeInSeconds=start.timestamp(),
            durationInSeconds=2700, activityType='RUNNING',
            activeKilocalories=460))
        pending = self.client.get(path).json()['pending']
        self.assertEqual(len(pending), 2)
        self.assertFalse(OwnWorkout.objects.exists())
        for i, row in enumerate(pending):
            fresh = self.client.get(
                path + '?session=' + str(row['id'])).json()
            body = dict(id=row['id'], matches=fresh['matches'],
                        kind='separate')
            if i:
                body.update(kind='own', pk=OwnWorkout.objects.get().pk)
            self.assertEqual(self.client.post(path, body, format='json')
                             .status_code, 200)
        diary = self.client.get('/api/training/own/').json()
        self.assertEqual(len(diary), 1)
        self.assertEqual({s['source'] for s in diary[0]['sensors']},
                         {'whoop', 'garmin'})
