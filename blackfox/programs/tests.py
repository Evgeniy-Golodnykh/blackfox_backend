from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from programs.models import (
    ProgramDay, ProgramEnrollment, ProgramSchedule, TrainingProgram,
    WorkoutLog,
)

User = get_user_model()
START = date(2026, 11, 2)


def make(name):
    return User.objects.create_user(
        username=name, email=f'{name}@example.com', password='Str0ng-pass-1',
        gender=User.Gender.FEMALE, role=User.Roles.USER)


def on(day):
    """Patch «today» to the given day of the program (1 — the start)."""

    return mock.patch('programs.views.local_today',
                      return_value=START + timedelta(days=day - 1))


class ProgramsLoadedTests(APITestCase):

    def test_closed_programs(self):
        self.assertEqual(
            set(TrainingProgram.objects.values_list('slug', flat=True)),
            {'hyrox', 'crossfit', 'running', 'functional',
             'running-10k', 'running-21k'})
        self.assertFalse(TrainingProgram.objects.filter(
            is_published=True).exists())

    def test_two_running_preparations(self):
        rows = {p.slug: (p.info.kind, p.info.weeks, p.schedule.mode)
                for p in TrainingProgram.objects.filter(
                    slug__startswith='running-')}
        self.assertEqual(rows, {
            'running-10k': ('once', 12, 'personal'),
            'running-21k': ('once', 16, 'personal')})


class ProgramApiTests(APITestCase):

    def setUp(self):
        self.program = TrainingProgram.objects.get(slug='hyrox')
        # Training on days 1, 3, 8 and 10; the rest are rest days.
        for day in (1, 3, 8, 10):
            ProgramDay.objects.create(
                program=self.program, day=day, title=f'День {day}',
                base=f'База {day}', hard=f'Сложно {day}' if day == 1 else '')
        self.anna = make('anna')
        self.client.force_authenticate(self.anna)

    def start(self):
        with on(1):
            return self.client.post('/api/programs/hyrox/start/')

    def test_a_closed_program_cant_be_started(self):
        response = self.start()
        self.assertEqual(response.status_code, 404)
        info = self.client.get('/api/programs/hyrox/')
        self.assertEqual(info.status_code, 404)
        self.assertFalse(info.json()['available'])

    def test_days_open_one_by_one_and_the_free_week(self):
        self.program.is_published = True
        self.program.save()
        data = self.start().json()
        self.assertEqual(data['current_day'], 1)
        self.assertEqual(data['today']['day'], 1)
        self.assertEqual([d['state'] for d in data['days']],
                         ['open', 'later', 'later', 'later'])

        with on(1):
            day = self.client.get('/api/programs/hyrox/days/1/').json()
            self.assertEqual(day['versions'], {
                'easy': 'База 1', 'base': 'База 1', 'hard': 'Сложно 1'})
            self.assertEqual(day['next_day'], 3)
            self.assertEqual(
                self.client.get('/api/programs/hyrox/days/3/').status_code,
                403)

        with on(2):
            data = self.client.get('/api/programs/hyrox/').json()
            self.assertIsNone(data['today'])  # a rest day
            self.assertEqual(data['next_day'], 3)

        # Day 8 has come, but the free week is over.
        with on(8):
            data = self.client.get('/api/programs/hyrox/').json()
            self.assertEqual(data['today']['state'], 'paywall')
            response = self.client.get('/api/programs/hyrox/days/8/')
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json()['state'], 'paywall')
            # Paid days open; the free week stays open.
            ProgramEnrollment.objects.update(
                paid_until=START + timedelta(days=36))
            self.assertEqual(
                self.client.get('/api/programs/hyrox/days/8/').status_code,
                200)
            self.assertEqual(
                self.client.get('/api/programs/hyrox/days/10/').status_code,
                403)  # not yet

    def test_stale_log(self):
        self.program.is_published = True
        self.program.save()
        self.start()
        with on(1):
            def put(version, result):
                return self.client.put('/api/programs/hyrox/days/1/', {
                    'version': version, 'result': result}, format='json')
            conflict = self.client.put(
                '/api/programs/hyrox/days/1/',
                {'plan_version': 'old', 'result': 'A'}, format='json')
            self.assertEqual(conflict.status_code, 409)
            self.assertFalse(WorkoutLog.objects.exists())
            a = put(None, 'A')
            self.assertEqual(put(None, 'A').status_code, 200)
            self.assertEqual(put(a.data['log']['version'], 'B').status_code,
                             200)
            self.assertEqual(put(None, 'A').status_code, 409)
            self.assertEqual(WorkoutLog.objects.get().result, 'B')

    def test_the_diary(self):
        self.program.is_published = True
        self.program.save()
        self.start()
        with on(1):
            response = self.client.put(
                '/api/programs/hyrox/days/1/',
                {'level': 'hard', 'result': '25:40', 'feel': 4},
                format='json')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['log']['result'], '25:40')
            bad = self.client.put('/api/programs/hyrox/days/1/',
                                  {'feel': 9}, format='json')
            self.assertEqual(bad.status_code, 400)
        with on(3):
            # Editing later keeps the day it was done.
            self.client.put('/api/programs/hyrox/days/1/',
                            {'note': 'Тяжело'}, format='json')
            log = WorkoutLog.objects.get()
            self.assertEqual((log.done_on, log.result, log.note),
                             (START, '25:40', 'Тяжело'))
            data = self.client.get('/api/programs/hyrox/').json()
            self.assertEqual(data['days'][0]['done'], True)
            self.assertEqual(data['days'][0]['level'], 'hard')
            self.assertEqual(data['done_count'], 1)
            diary = self.client.get('/api/programs/hyrox/diary/').json()
            self.assertEqual([(e['day'], e['level']) for e in diary],
                             [(1, 'hard')])
            # A future day can't be logged.
            self.assertEqual(self.client.put(
                '/api/programs/hyrox/days/8/', {'result': 'x'},
                format='json').status_code, 403)
            self.client.delete('/api/programs/hyrox/days/1/')
            self.assertFalse(WorkoutLog.objects.exists())

    def test_someone_elses_progress_is_not_shown(self):
        self.program.is_published = True
        self.program.save()
        self.start()
        self.client.force_authenticate(make('olga'))
        self.assertEqual(self.client.get('/api/programs/').json(), [])
        with on(1):
            self.assertEqual(self.client.get(
                '/api/programs/hyrox/days/1/').status_code, 404)

    def test_starting_again_keeps_the_progress(self):
        self.program.is_published = True
        self.program.save()
        self.start()
        with on(5):
            data = self.client.post('/api/programs/hyrox/start/').json()
        self.assertEqual(data['started_on'], START.isoformat())
        self.assertEqual(data['current_day'], 5)


class WorkoutReminderTests(APITestCase):

    def setUp(self):
        self.program = TrainingProgram.objects.get(slug='hyrox')
        self.program.is_published = True
        self.program.save()
        for day in (1, 3, 8):
            ProgramDay.objects.create(program=self.program, day=day,
                                      title=f'День {day}', base='x')
        self.anna = make('anna')
        ProgramEnrollment.objects.create(user=self.anna,
                                         program=self.program,
                                         started_on=START)

    def message(self, day):
        from programs.bot import workout_message
        return workout_message(self.anna, START + timedelta(days=day - 1))

    def test_today_open_and_not_done(self):
        message = self.message(1)
        self.assertEqual(message.kind, 'workout')
        self.assertIn('Hyrox · день 1', message.text)
        self.assertEqual(message.button,
                         ('Открыть тренировку',
                          '/more/online-programs/hyrox/hyrox/days/1'))

    def test_quiet_on_rest_days_done_days_and_behind_the_paywall(self):
        self.assertIsNone(self.message(2))  # rest
        WorkoutLog.objects.create(user=self.anna, day=ProgramDay.objects.get(
            program=self.program, day=3), done_on=START)
        self.assertIsNone(self.message(3))  # already done
        self.assertIsNone(self.message(8))  # the free week is over
        ProgramEnrollment.objects.update(
            paid_until=START + timedelta(days=30))
        self.assertIsNotNone(self.message(8))

    def test_a_closed_program_is_quiet(self):
        self.program.is_published = False
        self.program.save()
        self.assertIsNone(self.message(1))


class AdminProgramsApiTests(APITestCase):

    def setUp(self):
        self.boss = make('boss')
        self.boss.role = User.Roles.ADMIN
        self.boss.save()
        self.client.force_authenticate(self.boss)

    def test_write_days_and_open_the_program(self):
        url = '/api/admin/programs/hyrox/'
        created = self.client.post(url + 'days/', {
            'day': 1, 'title': 'Бег и станции', 'base': '## Разминка'},
            format='json')
        self.assertEqual(created.status_code, 201)
        twice = self.client.post(url + 'days/', {
            'day': 1, 'title': 'x', 'base': 'x'}, format='json')
        self.assertEqual(twice.status_code, 400)
        self.client.put(url + 'days/1/', {'easy': 'Легче', 'day': 2},
                        format='json')
        row = ProgramDay.objects.get()
        self.assertEqual((row.day, row.easy), (2, 'Легче'))
        closed = self.client.patch(url, {'is_published': True},
                                   format='json')
        self.assertEqual(closed.status_code, 400)  # calendar needs a date
        data = self.client.patch(url, {'is_published': True,
                                       'starts_on': '2026-12-01'},
                                 format='json').json()
        self.assertTrue(data['is_published'])
        self.assertEqual(data['days'], [{'day': 2, 'title': 'Бег и станции',
                                         'date': '2026-12-02'}])
        listed = self.client.get('/api/admin/programs/').json()
        self.assertEqual(len(listed), 6)  # four + two preparations
        self.assertEqual(self.client.delete(url + 'days/2/').status_code, 204)

    def test_label_on_the_card(self):
        url = '/api/admin/programs/crossfit/'
        data = self.client.patch(url, {'label': ' pro '},
                                 format='json').json()
        self.assertEqual(data['label'], 'PRO')
        self.client.force_authenticate(make('anna'))
        catalog = {row['program']: row for row in self.client.get(
            '/api/programs/catalog/').json()}
        self.assertEqual(catalog['crossfit']['label'], 'PRO')
        self.assertEqual(catalog['hyrox']['label'], '')
        self.client.force_authenticate(self.boss)
        self.assertEqual(self.client.patch(
            url, {'label': 'X' * 13}, format='json').status_code, 400)
        self.assertEqual(self.client.patch(
            url, {'label': ''}, format='json').json()['label'], '')

    def test_clients_cant(self):
        self.client.force_authenticate(make('anna'))
        self.assertEqual(
            self.client.get('/api/admin/programs/').status_code, 403)
        self.assertEqual(self.client.post(
            '/api/admin/programs/hyrox/days/',
            {'day': 1, 'title': 'x', 'base': 'x'}, format='json',
        ).status_code, 403)


class ImportAndPriceTests(APITestCase):

    def setUp(self):
        boss = make('boss')
        boss.role = User.Roles.ADMIN
        boss.save()
        self.client.force_authenticate(boss)
        self.url = '/api/admin/programs/hyrox/'
        self.program = TrainingProgram.objects.get(slug='hyrox')

    def days(self, *numbers):
        return [{'day': n, 'title': f'Тема {n}', 'base': f'База {n}',
                 'easy': '', 'hard': f'Сложно {n}'} for n in numbers]

    def test_import_needs_calendar_start(self):
        ProgramSchedule.objects.update_or_create(
            program=self.program, defaults=dict(mode='calendar',
                                                starts_on=None))
        result = self.client.post(
            self.url + 'import/', {'days': self.days(1), 'publish': True},
            format='json')
        self.assertEqual(result.status_code, 400)
        self.assertFalse(self.program.days.exists())

    def test_publish_with_import(self):
        ProgramSchedule.objects.update_or_create(
            program=self.program, defaults=dict(mode='calendar',
                                                starts_on='2026-12-21'))
        self.program.is_published = False
        self.program.save()
        result = self.client.post(
            self.url + 'import/', {'days': self.days(1), 'publish': True},
            format='json')
        self.assertEqual(result.status_code, 200, result.data)
        self.program.refresh_from_db()
        self.assertTrue(self.program.is_published)

    def test_unapproved_import_does_not_publish_or_write(self):
        from programs.models import ProgramReview

        self.program.is_published = False
        self.program.save()
        ProgramReview.objects.create(program=self.program)
        result = self.client.post(
            self.url + 'import/', {'days': self.days(1), 'publish': True},
            format='json')
        self.assertEqual(result.status_code, 400)
        self.program.refresh_from_db()
        self.assertFalse(self.program.is_published)
        self.assertFalse(self.program.days.exists())

    def test_upload_adds_and_rewrites(self):
        ProgramDay.objects.create(program=self.program, day=1,
                                  title='Старое', base='старое')
        data = self.client.post(self.url + 'import/',
                                {'days': self.days(1, 3, 5)},
                                format='json').json()
        self.assertEqual((data['created'], data['updated'], data['deleted']),
                         (2, 1, 0))
        self.assertEqual(ProgramDay.objects.get(day=1).title, 'Тема 1')
        self.assertEqual(ProgramDay.objects.get(day=5).hard, 'Сложно 5')

    def test_replace_drops_the_rest_and_bad_uploads_change_nothing(self):
        self.client.post(self.url + 'import/', {'days': self.days(1, 2, 3)},
                         format='json')
        data = self.client.post(self.url + 'import/',
                                {'days': self.days(2), 'replace': True},
                                format='json').json()
        self.assertEqual(data['deleted'], 2)
        self.assertEqual(
            list(ProgramDay.objects.values_list('day', flat=True)), [2])
        twice = self.client.post(self.url + 'import/',
                                 {'days': self.days(4, 4), 'replace': True},
                                 format='json')
        self.assertEqual(twice.status_code, 400)
        empty_base = self.days(6)
        empty_base[0]['base'] = ''
        self.assertEqual(self.client.post(
            self.url + 'import/', {'days': empty_base},
            format='json').status_code, 400)
        self.assertEqual(
            list(ProgramDay.objects.values_list('day', flat=True)), [2])

    def test_price_set_in_the_app_and_shown_in_the_shop(self):
        self.assertIsNone(self.client.get(self.url).json()['price'])
        self.assertEqual(self.client.patch(self.url, {'price': 'abc'},
                                           format='json').status_code, 400)
        self.assertEqual(self.client.patch(
            self.url, {'price': 2490}, format='json').json()['price'], 2490)
        self.client.force_authenticate(make('anna'))
        catalog = {row['program']: row for row in
                   self.client.get('/api/programs/catalog/').json()}
        self.assertEqual(catalog['hyrox']['price'], 2490)
        self.assertIsNone(catalog['running']['price'])
        self.assertEqual(self.client.post(
            self.url + 'import/', {'days': self.days(1)},
            format='json').status_code, 403)

    def test_price_zero_makes_the_program_free(self):
        self.assertEqual(self.client.patch(
            self.url, {'price': 0}, format='json').json()['price'], 0)
        self.assertEqual(self.client.patch(self.url, {'price': -5},
                                           format='json').status_code, 400)
        self.client.force_authenticate(make('anna'))
        catalog = {row['program']: row for row in
                   self.client.get('/api/programs/catalog/').json()}
        self.assertEqual(catalog['hyrox']['price'], 0)
        ProgramEnrollment.objects.create(user=make('ivan'),
                                         program=self.program,
                                         started_on=date(2026, 11, 2))
        self.client.force_authenticate(User.objects.get(username='boss'))
        [row] = self.client.get(self.url + 'clients/').json()
        self.assertEqual((row['paid'], row['free']), (True, True))


class CalendarProgramTests(APITestCase):
    """One stream for everyone: day 1 is the program's start date."""

    def setUp(self):
        self.program = TrainingProgram.objects.get(slug='hyrox')
        self.program.is_published = True
        self.program.save()
        ProgramSchedule.objects.filter(program=self.program).update(
            mode='calendar', starts_on=START)
        for day in (1, 3, 10, 12, 20):
            ProgramDay.objects.create(program=self.program, day=day,
                                      title=f'День {day}', base='x')
        self.anna = make('anna')
        self.client.force_authenticate(self.anna)

    def test_joining_mid_stream_starts_at_todays_day(self):
        with on(10):  # anna joins on the program's 10th day
            data = self.client.post('/api/programs/hyrox/start/').json()
        self.assertEqual(data['mode'], 'calendar')
        self.assertEqual(data['current_day'], 10)
        self.assertEqual(data['today']['day'], 10)
        self.assertEqual([d['day'] for d in data['days']], [10, 12, 20])
        self.assertEqual(data['trial_left'], 7)
        with on(10):
            self.assertEqual(self.client.get(
                '/api/programs/hyrox/days/3/').json()['state'], 'before')
        # The free week runs from joining: day 16 is its last day.
        with on(16):
            data = self.client.get('/api/programs/hyrox/').json()
            self.assertEqual(data['trial_left'], 1)
            self.assertEqual(data['days'][1]['state'], 'open')  # day 12
        with on(20):
            data = self.client.get('/api/programs/hyrox/').json()
            self.assertEqual(data['today']['state'], 'paywall')
            self.assertEqual(data['trial_left'], 0)

    def test_access_by_dates_shows_the_days_before_joining(self):
        with on(10):
            self.client.post('/api/programs/hyrox/start/')
        enrollment = ProgramEnrollment.objects.get(user=self.anna)
        boss = make('boss')
        boss.role = User.Roles.ADMIN
        boss.save()
        self.client.force_authenticate(boss)
        url = (f'/api/admin/programs/hyrox/clients/{enrollment.pk}/'
               'access/')
        self.assertEqual(self.client.post(url, {
            'access_from': '2026-11-20', 'paid_until': '2026-11-10',
        }, format='json').status_code, 400)
        row = self.client.post(url, {
            'access_from': '2026-10-01',  # before day 1: from day 1
            'paid_until': str(START + timedelta(days=24)),  # day 25
        }, format='json').json()
        self.assertEqual(row['visible_from'], str(START))
        self.client.force_authenticate(self.anna)
        with on(10):
            data = self.client.get('/api/programs/hyrox/').json()
            self.assertEqual([d['day'] for d in data['days']],
                             [1, 3, 10, 12, 20])
            self.assertEqual(self.client.get(
                '/api/programs/hyrox/days/3/').status_code, 200)
        with on(20):
            self.assertEqual(self.client.get(
                '/api/programs/hyrox/').json()['today']['state'], 'open')
        with on(26):  # access ran out: the paid days close again
            self.assertEqual(self.client.get(
                '/api/programs/hyrox/days/20/').json()['state'], 'paywall')
            self.assertEqual(self.client.get(
                '/api/programs/hyrox/days/3/').status_code, 200)
        self.client.force_authenticate(boss)
        self.client.delete(url)
        enrollment.refresh_from_db()
        self.assertIsNone(enrollment.access_from)
        self.client.force_authenticate(self.anna)
        with on(10):
            self.assertEqual(self.client.get(
                '/api/programs/hyrox/days/3/').json()['state'], 'before')

    def test_two_clients_share_the_day(self):
        olga = make('olga')
        with on(3):
            self.client.post('/api/programs/hyrox/start/')
            self.client.force_authenticate(olga)
            self.client.post('/api/programs/hyrox/start/')
        with on(12):
            a = ProgramEnrollment.objects.get(user=self.anna)
            o = ProgramEnrollment.objects.get(user=olga)
            from programs.access import current_day
            self.assertEqual(current_day(a, START + timedelta(days=11)), 12)
            self.assertEqual(current_day(o, START + timedelta(days=11)), 12)

    def test_joining_before_the_start(self):
        with on(-4):  # five days before day 1
            data = self.client.post('/api/programs/hyrox/start/').json()
        self.assertIsNone(data['today'])
        self.assertEqual(data['current_day'], -4)
        self.assertEqual(data['next_day'], 1)
        with on(7):  # the free week counts from day 1
            self.assertEqual(self.client.get(
                '/api/programs/hyrox/').json()['trial_left'], 1)

    def test_admin_is_told_when_workouts_run_out(self):
        from programs.alerts import alert_schedule_gaps
        with self.settings(TELEGRAM_NOTIFY_CHAT_ID='1'), mock.patch(
                'tgbot.telegram_api.send_message',
                return_value='sent') as send:
            # Day 20 is START+19: plenty left on day 1.
            self.assertEqual(alert_schedule_gaps(START), 0)
            today = START + timedelta(days=16)
            self.assertEqual(alert_schedule_gaps(today), 1)
            self.assertIn('расписаны до', send.call_args[0][1])
            self.assertEqual(alert_schedule_gaps(today), 0)  # once a day


def admin_user():
    user = make('boss')
    user.role = User.Roles.ADMIN
    user.save()
    return user


class OneOffProgramTests(APITestCase):
    """A one-off program: the admin creates it in the app, the client
    picks the start date, days fall on dates from it, the admin opens the
    whole program once paid."""

    def setUp(self):
        self.boss = admin_user()
        self.client.force_authenticate(self.boss)
        response = self.client.post('/api/admin/programs/', {
            'sport': 'running', 'title': 'Подготовка к 10 км',
            'summary': 'С нуля до 10 км', 'weeks': 12, 'days_per_week': 3,
            'minutes': 45, 'price': 4990}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.slug = response.json()['slug']
        for day in (1, 3, 9, 15):
            ProgramDay.objects.create(
                program_id=TrainingProgram.objects.get(slug=self.slug).pk,
                day=day, title=f'День {day}', base=f'База {day}')
        self.client.patch(f'/api/admin/programs/{self.slug}/',
                          {'is_published': True}, format='json')
        self.anna = make('anna')
        self.client.force_authenticate(self.anna)

    def at(self, day):
        """Patch «today» in both the client's and the admin's views."""

        today = START + timedelta(days=day - 1)
        return mock.patch('programs.views.local_today',
                          return_value=today)

    def test_created_closed_card_in_the_catalog(self):
        self.assertEqual(self.slug, 'running-1')
        self.client.force_authenticate(self.boss)
        data = self.client.get(f'/api/admin/programs/{self.slug}/').json()
        self.assertEqual((data['kind'], data['mode'], data['weeks'],
                          data['price']), ('once', 'personal', 12, 4990))
        catalog = {row['program']: row for row in
                   self.client.get('/api/programs/catalog/').json()}
        card = catalog[self.slug]
        self.assertEqual((card['sport'], card['kind'], card['weeks'],
                          card['days_per_week'], card['minutes']),
                         ('running', 'once', 12, 3, 45))
        self.assertNotIn('kind', catalog['hyrox'])

    def test_create_needs_title_sport_and_weeks(self):
        self.client.force_authenticate(self.boss)
        response = self.client.post('/api/admin/programs/', {
            'sport': 'chess', 'title': ' '}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.json()),
                         {'title', 'sport', 'weeks'})
        self.client.force_authenticate(self.anna)
        self.assertEqual(self.client.post('/api/admin/programs/', {
            'sport': 'running', 'title': 'x', 'weeks': 4}).status_code, 403)

    def test_start_on_a_picked_date(self):
        with self.at(1):
            data = self.client.post(f'/api/programs/{self.slug}/start/', {
                'starts_on': (START + timedelta(days=6)).isoformat()},
                format='json').json()
        self.assertEqual(data['kind'], 'once')
        self.assertEqual(data['starts_on'], '2026-11-08')
        self.assertEqual(data['ends_on'], '2027-01-30')  # 12 weeks
        self.assertEqual(data['current_day'], -5)
        self.assertTrue(data['can_reschedule'])
        self.assertEqual([d['date'] for d in data['days']],
                         ['2026-11-08', '2026-11-10', '2026-11-16',
                          '2026-11-22'])
        self.assertEqual({d['state'] for d in data['days']}, {'later'})

    def test_start_date_limits(self):
        with self.at(1):
            past = self.client.post(f'/api/programs/{self.slug}/start/', {
                'starts_on': '2026-11-01'}, format='json')
            far = self.client.post(f'/api/programs/{self.slug}/start/', {
                'starts_on': '2027-06-01'}, format='json')
            today = self.client.post(f'/api/programs/{self.slug}/start/')
        self.assertEqual((past.status_code, far.status_code), (400, 400))
        self.assertEqual(today.json()['starts_on'], START.isoformat())

    def test_move_the_start_until_something_is_done(self):
        url = f'/api/programs/{self.slug}/start/'
        with self.at(1):
            self.client.post(url)
            moved = self.client.post(url, {'starts_on': '2026-11-04'},
                                     format='json').json()
        self.assertEqual(moved['starts_on'], '2026-11-04')
        with self.at(3):
            self.client.put(f'/api/programs/{self.slug}/days/1/',
                            {'result': 'ok'}, format='json')
            again = self.client.post(url, {'starts_on': '2026-11-06'},
                                     format='json')
            self.assertEqual(again.status_code, 400)
            self.assertFalse(self.client.get(
                f'/api/programs/{self.slug}/').json()['can_reschedule'])

    def test_free_week_then_bought_for_good(self):
        url = f'/api/programs/{self.slug}/'
        admin = f'/api/admin/programs/{self.slug}/'
        with self.at(1):
            self.client.post(f'{url}start/')
        with self.at(9):
            self.assertEqual(self.client.get(f'{url}days/9/').status_code,
                             403)
        enrollment = ProgramEnrollment.objects.get(user=self.anna)
        self.client.force_authenticate(self.boss)
        with mock.patch('programs.admin_api.local_today',
                        return_value=START + timedelta(days=8)):
            clients = self.client.get(f'{admin}clients/').json()
            self.assertEqual([(c['name'], c['paid']) for c in clients],
                             [('anna', False)])
            opened = self.client.post(
                f'{admin}clients/{enrollment.pk}/access/').json()
        self.assertEqual(opened['paid_until'], '2027-01-24')
        self.client.force_authenticate(self.anna)
        with self.at(9):
            self.assertEqual(self.client.get(f'{url}days/9/').status_code,
                             200)
        # Still open long after the program's end.
        with self.at(200):
            self.assertTrue(self.client.get(url).json()['paid'])
            self.assertEqual(self.client.get(f'{url}days/15/').status_code,
                             200)
        self.client.force_authenticate(self.boss)
        self.client.delete(f'{admin}clients/{enrollment.pk}/access/')
        enrollment.refresh_from_db()
        self.assertIsNone(enrollment.paid_until)


class SubscriptionAccessTests(APITestCase):

    def test_access_adds_30_days(self):
        program = TrainingProgram.objects.get(slug='running')
        anna = make('anna')
        enrollment = ProgramEnrollment.objects.create(
            user=anna, program=program, started_on=START)
        self.client.force_authenticate(admin_user())
        url = f'/api/admin/programs/running/clients/{enrollment.pk}/access/'
        with mock.patch('programs.admin_api.local_today', return_value=START):
            first = self.client.post(url).json()
            second = self.client.post(url).json()
        self.assertEqual(first['paid_until'], '2026-12-01')
        self.assertEqual(second['paid_until'], '2026-12-31')
        self.assertTrue(first['paid'])
        self.assertEqual(self.client.get(
            '/api/admin/programs/running/').json()['kind'], 'subscription')


class StaffPreviewTests(APITestCase):
    """The admin and the program's coaches see every day, no start, no
    free week, no paywall; a client who hasn't started sees the titles."""

    def setUp(self):
        self.program = TrainingProgram.objects.get(slug='hyrox')
        for day in (1, 3, 8, 40):
            ProgramDay.objects.create(program=self.program, day=day,
                                      title=f'День {day}', base=f'База {day}')

    def test_admin_sees_every_day_of_a_closed_program(self):
        boss = make('boss')
        boss.role = User.Roles.ADMIN
        boss.save()
        self.client.force_authenticate(boss)
        with on(1):
            data = self.client.get('/api/programs/hyrox/').json()
            day = self.client.get('/api/programs/hyrox/days/40/')
            write = self.client.put('/api/programs/hyrox/days/40/',
                                    {'level': 'base'}, format='json')
        self.assertTrue(data['preview'])
        self.assertEqual([d['state'] for d in data['days']], ['open'] * 4)
        self.assertEqual(day.status_code, 200)
        self.assertEqual(day.json()['versions']['base'], 'База 40')
        self.assertEqual(write.status_code, 403)

    def test_program_coach_yes_other_coach_no(self):
        from programs.models import ProgramAuthor
        coach, other = make('coach'), make('other')
        for user in (coach, other):
            user.role = User.Roles.COACH
            user.save()
        ProgramAuthor.objects.create(program=self.program, user=coach)
        self.client.force_authenticate(coach)
        with on(1):
            self.assertEqual(self.client.get(
                '/api/programs/hyrox/days/8/').status_code, 200)
        self.client.force_authenticate(other)
        with on(1):
            self.assertEqual(self.client.get(
                '/api/programs/hyrox/days/8/').status_code, 404)

    def test_a_client_before_starting_sees_the_titles(self):
        self.program.is_published = True
        self.program.save()
        self.client.force_authenticate(make('anna'))
        with on(1):
            response = self.client.get('/api/programs/hyrox/')
        self.assertEqual(response.status_code, 404)
        self.assertEqual([d['title'] for d in response.json()['preview_days']],
                         ['День 1', 'День 3', 'День 8'])


class LeaveProgramTests(APITestCase):
    """«Выйти из программы»: out of the calendar and the bot; back as it
    was — the diary, the start and the paid days, no second free week."""

    def setUp(self):
        self.program = TrainingProgram.objects.get(slug='hyrox')
        self.program.is_published = True
        self.program.save()
        for day in (1, 3, 8):
            ProgramDay.objects.create(program=self.program, day=day,
                                      title=f'День {day}', base='База')
        self.anna = make('anna')
        self.client.force_authenticate(self.anna)
        with on(1):
            self.client.post('/api/programs/hyrox/start/')
            self.client.put('/api/programs/hyrox/days/1/',
                            {'level': 'base', 'feel': 4}, format='json')

    def test_leave_and_come_back(self):
        with on(5):
            response = self.client.post('/api/programs/hyrox/leave/')
            self.assertEqual(response.status_code, 204)
            mine = self.client.get('/api/programs/').json()
            self.assertEqual([p['slug'] for p in mine], [])
            info = self.client.get('/api/programs/hyrox/')
            self.assertEqual(info.status_code, 404)
            self.assertTrue(info.json()['left'])
            self.assertEqual(self.client.get(
                '/api/programs/hyrox/days/1/').status_code, 404)
            # Twice — nothing to leave.
            self.assertEqual(self.client.post(
                '/api/programs/hyrox/leave/').status_code, 404)
        self.assertEqual(ProgramEnrollment.objects.get().left_on,
                         START + timedelta(days=4))

        # Back on day 9: the same start, so the free week is over.
        with on(9):
            data = self.client.post('/api/programs/hyrox/start/').json()
            self.assertEqual(data['current_day'], 9)
            self.assertEqual(data['today'], None)
            self.assertEqual(self.client.get(
                '/api/programs/hyrox/days/8/').json()['state'], 'paywall')
        enrollment = ProgramEnrollment.objects.get()
        self.assertIsNone(enrollment.left_on)
        self.assertEqual(enrollment.started_on, START)
        self.assertEqual(WorkoutLog.objects.filter(user=self.anna).count(), 1)

    def test_the_bot_and_reminders_skip_it(self):
        from programs.bot import workout_message
        from programs.reminders import access_message

        day3 = START + timedelta(days=2)
        self.assertIsNotNone(workout_message(self.anna, day3))
        with on(3):
            self.client.post('/api/programs/hyrox/leave/')
        self.assertIsNone(workout_message(self.anna, day3))
        with mock.patch('programs.reminders.reminder_kind') as kind:
            access_message(self.anna, START + timedelta(days=7))
            kind.assert_not_called()
