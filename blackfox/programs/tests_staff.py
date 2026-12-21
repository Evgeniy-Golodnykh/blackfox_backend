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
        return self.client.post(f'{self.url}authors/', {'user': coach.pk},
                                format='json').json()

    def test_the_coach_is_told_once(self):
        with mock.patch('programs.bot.tell_coaches') as tell:
            with self.captureOnCommitCallbacks(execute=True):
                self.add_author(self.fox)
                self.add_author(self.fox)
        self.assertEqual(tell.call_count, 1)
        lookup, text = tell.call_args.args
        self.assertEqual(lookup, {'user': self.fox})
        self.assertIn('«Hyrox»', text)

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


@mock.patch('programs.bot.tell_authors')
@mock.patch('programs.bot.tell_admin')
class CoachProgramTests(APITestCase):
    """A program coach makes their own program: a draft they fill in, sent
    for review; the admin approves it (then the coach may open it) or
    returns it with a comment."""

    def setUp(self):
        from programs.models import CoachDuties

        self.boss = user_with('boss', User.Roles.ADMIN)
        self.fox = user_with('fox', User.Roles.COACH)
        CoachDuties.objects.create(user=self.fox, nutrition=False,
                                   programs=True)
        self.client.force_authenticate(self.fox)
        response = self.client.post(ADMIN_URL, {
            'kind': 'subscription', 'sport': 'functional',
            'title': 'Гиря каждый день', 'days_per_week': 5, 'minutes': 40,
            'price': 1990, 'new_direction': 'Гиревой спорт'},
            format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.slug = response.json()['slug']
        self.url = f'{ADMIN_URL}{self.slug}/'

    def review(self, action, **extra):
        return self.client.post(self.url + 'review/',
                                {'action': action, **extra}, format='json')

    def test_draft_review_approve_open(self, admin, authors):
        data = self.client.get(self.url).json()
        self.assertEqual(data['review']['status'], 'draft')
        self.assertEqual(data['review']['proposed_price'], 1990)
        self.assertIsNone(data['price'])  # only proposed
        self.assertEqual([a['username'] for a in data['authors']], ['fox'])
        # A draft's card is the coach's to edit; opening isn't.
        self.assertEqual(self.client.patch(self.url, {
            'title': 'Гиря 365', 'minutes': 45}, format='json').status_code,
            200)
        self.assertEqual(self.client.patch(self.url, {
            'is_published': True, 'starts_on': START.isoformat()},
            format='json').status_code, 400)
        self.assertEqual(self.review('submit').status_code, 400)  # empty
        ProgramDay.objects.create(program=TrainingProgram.objects.get(
            slug=self.slug), day=1, title='Махи', base='x')
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.review('submit').json()['review']
                             ['status'], 'review')
        self.assertIn('Гиревой спорт', admin.call_args.args[0])
        # Under review: the card is locked for the coach.
        self.assertEqual(self.client.patch(self.url, {'title': 'x'},
                                           format='json').status_code, 403)
        self.assertEqual(self.review('approve').status_code, 400)
        self.client.force_authenticate(self.boss)
        with self.captureOnCommitCallbacks(execute=True):
            self.review('approve')
        self.assertIn('одобрена', authors.call_args.args[1])
        self.client.force_authenticate(self.fox)
        self.assertEqual(self.client.patch(self.url, {
            'is_published': True, 'starts_on': START.isoformat()},
            format='json').status_code, 200)

    def test_returned_with_a_comment(self, admin, authors):
        ProgramDay.objects.create(program=TrainingProgram.objects.get(
            slug=self.slug), day=1, title='Махи', base='x')
        self.review('submit')
        self.client.force_authenticate(self.boss)
        with self.captureOnCommitCallbacks(execute=True):
            data = self.review('return', comment='Добавьте разминку').json()
        self.assertEqual((data['review']['status'],
                          data['review']['comment']),
                         ('returned', 'Добавьте разминку'))
        self.assertIn('Добавьте разминку', authors.call_args.args[1])
        self.client.force_authenticate(self.fox)
        alerts = self.client.get('/api/staff/programs/').json()[0][
            'stats']['alerts']
        self.assertIn('returned', [a['kind'] for a in alerts])
        self.assertEqual(self.client.patch(self.url, {'title': 'Гиря 2'},
                                           format='json').status_code, 200)

    def test_a_nutrition_coach_cant_make_programs(self, *_):
        wolf = user_with('wolf', User.Roles.COACH)
        self.client.force_authenticate(wolf)
        self.assertEqual(self.client.post(ADMIN_URL, {
            'kind': 'once', 'sport': 'running', 'title': 'x', 'weeks': 4},
            format='json').status_code, 403)


class AddClientTests(APITestCase):
    """The admin or the program's coach adds a client with paid access;
    staff aren't counted among the participants."""

    def setUp(self):
        self.boss = user_with('boss', User.Roles.ADMIN)
        self.fox = user_with('fox', User.Roles.COACH)
        self.program = TrainingProgram.objects.get(slug='hyrox')
        from programs.models import ProgramAuthor
        ProgramAuthor.objects.create(program=self.program, user=self.fox)
        self.anna = make('anna')
        self.anna.first_name = 'Анна'
        self.anna.save()
        self.url = f'{ADMIN_URL}hyrox/'

    def test_find_and_add(self):
        self.client.force_authenticate(self.fox)
        found = self.client.get(f'{self.url}candidates/', {'q': 'Анн'}).json()
        self.assertEqual([(f['name'], f['email'], f['enrollment'])
                          for f in found],
                         [('Анна', 'an***@example.com', None)])
        self.assertEqual(self.client.get(f'{self.url}candidates/',
                                         {'q': 'fox'}).json(), [])
        with mock.patch('programs.bot.tell_client') as tell:
            with self.captureOnCommitCallbacks(execute=True):
                added = self.client.post(f'{self.url}clients/',
                                         {'user': self.anna.pk},
                                         format='json')
        self.assertEqual(added.status_code, 201)
        self.assertTrue(added.json()['paid'])
        self.assertEqual(tell.call_args.args[2],
                         '/more/online-programs/hyrox/hyrox')
        again = self.client.post(f'{self.url}clients/',
                                 {'user': self.anna.pk}, format='json')
        self.assertEqual(again.status_code, 200)
        self.assertEqual(ProgramEnrollment.objects.filter(
            user=self.anna).count(), 1)
        staff = self.client.post(f'{self.url}clients/',
                                 {'user': self.boss.pk}, format='json')
        self.assertEqual(staff.status_code, 400)

    def test_staff_are_not_participants(self):
        for user in (self.boss, self.fox, self.anna):
            ProgramEnrollment.objects.create(user=user, program=self.program,
                                             started_on=START)
        self.client.force_authenticate(self.boss)
        names = [c['name'] for c in self.client.get(
            f'{self.url}clients/').json()]
        self.assertEqual(names, ['Анна'])
        rows = self.client.get('/api/staff/participants/').json()
        self.assertEqual([r['username'] for r in rows], ['anna'])
        self.assertEqual(self.client.get(self.url).json()['clients'], 1)


class PhotoClearDeleteTests(APITestCase):
    """The program's own photo, clearing its workouts, deleting it."""

    def setUp(self):
        import tempfile

        from django.test import override_settings

        media = override_settings(MEDIA_ROOT=tempfile.mkdtemp())
        media.enable()
        self.addCleanup(media.disable)
        self.boss = user_with('boss', User.Roles.ADMIN)
        self.client.force_authenticate(self.boss)
        self.slug = self.client.post(ADMIN_URL, {
            'sport': 'running', 'title': 'Подготовка к 5 км',
            'summary': 'x', 'weeks': 4, 'days_per_week': 3, 'minutes': 40,
            'price': 1000}, format='json').json()['slug']
        self.program = TrainingProgram.objects.get(slug=self.slug)
        for day in (1, 2, 3):
            ProgramDay.objects.create(program=self.program, day=day,
                                      title=f'День {day}', base='x')
        self.url = f'{ADMIN_URL}{self.slug}/'

    def test_photo_up_and_back(self):
        from io import BytesIO

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        buf = BytesIO()
        Image.new('RGB', (2400, 1200), 'red').save(buf, 'PNG')
        upload = SimpleUploadedFile('p.png', buf.getvalue(), 'image/png')
        response = self.client.post(f'{self.url}photo/', {'image': upload},
                                    format='multipart')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn('/media/programs/', response.json()['photo'])
        row = [r for r in self.client.get('/api/programs/catalog/').json()
               if r['program'] == self.slug][0]
        self.assertEqual(row['photo'], response.json()['photo'])
        self.assertEqual(Image.open(self.program.photo.image.path).size,
                         (1600, 800))
        bad = SimpleUploadedFile('p.txt', b'nope', 'text/plain')
        self.assertEqual(self.client.post(f'{self.url}photo/', {
            'image': bad}, format='multipart').status_code, 400)
        self.client.delete(f'{self.url}photo/')
        row = [r for r in self.client.get('/api/programs/catalog/').json()
               if r['program'] == self.slug][0]
        self.assertIsNone(row['photo'])

    def test_clear_keeps_what_clients_did(self):
        anna = make('anna')
        WorkoutLog.objects.create(user=anna, day=self.program.days.get(day=2),
                                  done_on=START)
        response = self.client.delete(f'{self.url}days/')
        self.assertEqual(response.json(), {'deleted': 2, 'kept': 1})
        self.assertEqual(list(self.program.days.values_list('day',
                                                            flat=True)), [2])

    def test_keep_staff_history(self):
        from programs.models import ProgramAuthor, WorkoutComment

        author = user_with('author', User.Roles.COACH)
        ProgramAuthor.objects.create(program=self.program, user=author)
        day = self.program.days.first()

        def refused():
            response = self.client.delete(
                self.url + 'delete/',
                {'title': self.program.title},
                format='json',
            )
            self.assertEqual(response.status_code, 409)
            self.assertEqual(self.program.days.count(), 3)

        for user in (self.boss, author):
            ProgramEnrollment.objects.create(
                program=self.program, user=user, started_on=START)
            log = WorkoutLog.objects.create(user=user, day=day, done_on=START)
            refused()
            log.refresh_from_db()
            log.delete()
        note = WorkoutComment.objects.create(
            day=day, author=author, text='Вопрос'
        )
        refused()
        note.refresh_from_db()

    def test_delete_only_without_participants(self):
        url = f'{self.url}delete/'
        self.assertEqual(self.client.delete(url, {'title': 'другое'},
                                            format='json').status_code, 400)
        enrollment = ProgramEnrollment.objects.create(
            user=make('anna'), program=self.program, started_on=START)
        self.assertEqual(self.client.delete(url, {
            'title': 'подготовка к 5 км'}, format='json').status_code, 409)
        enrollment.delete()
        self.assertEqual(self.client.delete(url, {
            'title': 'подготовка к 5 км'}, format='json').status_code, 204)
        self.assertFalse(TrainingProgram.objects.filter(
            slug=self.slug).exists())
        self.assertEqual(self.client.delete(
            f'{ADMIN_URL}hyrox/delete/', {'title': 'Hyrox'},
            format='json').status_code, 400)
