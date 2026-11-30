from datetime import timedelta
from unittest import mock

from rest_framework.test import APITestCase

from programs.models import (
    ProgramDay, ProgramEnrollment, TrainingProgram, WorkoutLog,
)
from programs.tests import START, User, make

ADMIN_URL = '/api/admin/programs/'


def user_with(name, role):
    user = make(name)
    user.role = role
    user.save()
    return user


class ProgramCoachTests(APITestCase):
    """A coach the admin adds to a program fills it in, opens it and
    manages its participants; the card, price and type stay the admin's."""

    def setUp(self):
        self.boss = user_with('boss', User.Roles.ADMIN)
        self.fox = user_with('fox', User.Roles.COACH)
        self.wolf = user_with('wolf', User.Roles.COACH)
        self.program = TrainingProgram.objects.get(slug='hyrox')
        self.url = f'{ADMIN_URL}hyrox/'

    def as_(self, user):
        self.client.force_authenticate(user)

    def add_author(self, coach):
        self.as_(self.boss)
        data = self.client.post(f'{self.url}authors/', {'user': coach.pk},
                                format='json').json()
        return data

    def test_only_the_programs_they_lead(self):
        self.as_(self.fox)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.get('/api/staff/programs/').json(), [])
        authors = self.add_author(self.fox)['authors']
        self.assertEqual([a['username'] for a in authors], ['fox'])
        self.as_(self.fox)
        self.assertEqual([p['slug'] for p in self.client.get(
            '/api/staff/programs/').json()], ['hyrox'])
        self.assertEqual(self.client.post(f'{self.url}days/', {
            'day': 1, 'title': 'Бег', 'base': 'x'},
            format='json').status_code, 201)
        opened = self.client.patch(self.url, {
            'is_published': True, 'starts_on': START.isoformat()},
            format='json')
        self.assertEqual(opened.status_code, 200, opened.content)
        for patch in ({'price': 100}, {'title': 'Мой'}, {'mode': 'personal'}):
            self.assertEqual(self.client.patch(self.url, patch,
                                               format='json').status_code,
                             403)
        self.assertEqual(self.client.post(ADMIN_URL, {
            'sport': 'running', 'title': 'x', 'weeks': 4},
            format='json').status_code, 403)
        # Another coach — nothing.
        self.as_(self.wolf)
        self.assertEqual(self.client.post(f'{self.url}days/', {
            'day': 2, 'title': 'x', 'base': 'x'},
            format='json').status_code, 403)
        # Taken back.
        self.as_(self.boss)
        self.client.delete(f'{self.url}authors/', {'user': self.fox.pk},
                           format='json')
        self.as_(self.fox)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    @mock.patch('programs.admin_api.local_today',
                return_value=START + timedelta(days=9))
    def test_participants_numbers_and_diary(self, _):
        self.add_author(self.fox)
        day = ProgramDay.objects.create(program=self.program, day=1,
                                        title='Бег', base='x')
        anna, ivan, olga = make('anna'), make('ivan'), make('olga')
        ProgramEnrollment.objects.create(user=anna, program=self.program,
                                         started_on=START,
                                         paid_until=START + timedelta(30))
        ProgramEnrollment.objects.create(user=ivan, program=self.program,
                                         started_on=START + timedelta(6))
        olga_in = ProgramEnrollment.objects.create(
            user=olga, program=self.program, started_on=START)
        WorkoutLog.objects.create(user=anna, day=day, done_on=START,
                                  result='5 км')
        self.as_(self.fox)
        rows = {r['username']: r for r in self.client.get(
            '/api/staff/participants/').json()}
        self.assertEqual({k: r['status'] for k, r in rows.items()},
                         {'anna': 'paid', 'ivan': 'trial', 'olga': 'ended'})
        self.assertEqual(rows['anna']['done'], 1)
        stats = self.client.get('/api/staff/programs/').json()[0]['stats']
        self.assertEqual((stats['total'], stats['paid'], stats['trial'],
                          stats['ended']), (3, 1, 1, 1))
        diary = self.client.get(
            f"{self.url}clients/{rows['anna']['id']}/diary/").json()
        self.assertEqual(diary[0]['result'], '5 км')
        # The coach opens access for the one who paid.
        opened = self.client.post(f'{self.url}clients/{olga_in.pk}/access/')
        self.assertEqual(opened.status_code, 200)
        self.assertTrue(opened.json()['paid'])

    def test_duties_and_the_admin_creates_a_subscription(self):
        self.as_(self.fox)
        self.assertEqual(self.client.get('/api/users/me/').json()['duties'],
                         {'nutrition': True, 'programs': False})
        self.add_author(self.fox)
        changed = self.client.patch('/api/admin/users/fox/', {
            'duties': {'nutrition': False}}, format='json')
        self.assertEqual(changed.json()['duties'],
                         {'nutrition': False, 'programs': True})
        created = self.client.post(ADMIN_URL, {
            'kind': 'subscription', 'sport': 'hyrox', 'title': 'Hyrox Pro',
            'days_per_week': 5, 'minutes': 70}, format='json')
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual((created.json()['kind'], created.json()['mode']),
                         ('subscription', 'calendar'))
        once = self.client.post(ADMIN_URL, {
            'kind': 'once', 'sport': 'running', 'title': 'x'},
            format='json')
        self.assertIn('weeks', once.json())

    def test_the_shop_shows_the_programs_coach(self):
        self.add_author(self.fox)
        self.as_(make('anna'))
        row = next(r for r in self.client.get(
            '/api/programs/catalog/').json() if r['program'] == 'hyrox')
        self.assertEqual(row['authors'][0]['name'], 'fox')

    @mock.patch('programs.bot.tell_authors')
    def test_authors_hear_of_a_new_participant(self, tell):
        self.program.is_published = True
        self.program.save()
        self.as_(make('anna'))
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post('/api/programs/hyrox/start/')
        self.assertIn('Новый участник', tell.call_args.args[1])
