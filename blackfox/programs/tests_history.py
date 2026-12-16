from datetime import timedelta

from rest_framework.test import APITestCase

from programs.models import (
    OwnWorkout, ProgramDay, TrainingProgram, WorkoutLog,
)
from programs.tests import START, make
from programs.tests_personal import coach

URL = '/api/training/history/'


class HistoryTests(APITestCase):

    def setUp(self):
        self.anna = make('anna')
        program = TrainingProgram.objects.get(slug='hyrox')
        day = ProgramDay.objects.create(program=program, day=3, title='x',
                                        base='x', minutes=50)
        WorkoutLog.objects.create(user=self.anna, day=day,
                                  done_on=START + timedelta(days=2))
        for kind, on, done in (('run', 0, True), ('other', 4, True),
                               ('swim', 5, False)):
            OwnWorkout.objects.create(
                user=self.anna, kind=kind, done=done,
                done_on=START + timedelta(days=on),
                minutes=30 if kind == 'run' else None)

    def test_everything_done_in_order(self):
        self.client.force_authenticate(self.anna)
        self.assertEqual(self.client.get(URL).json()['workouts'], [
            {'date': str(START), 'sport': 'run', 'minutes': 30},
            {'date': str(START + timedelta(days=2)), 'sport': 'hyrox',
             'minutes': 50},
            {'date': str(START + timedelta(days=4)), 'sport': None,
             'minutes': None},
        ])

    def test_only_the_clients_coach(self):
        self.assertEqual(self.client.get(URL).status_code, 401)
        self.client.force_authenticate(coach('fox'))
        self.assertEqual(
            self.client.get(URL, {'user': 'anna'}).status_code, 403)
        # A client asking for someone else gets their own.
        self.client.force_authenticate(make('boris'))
        self.assertEqual(
            self.client.get(URL, {'user': 'anna'}).json()['workouts'], [])
