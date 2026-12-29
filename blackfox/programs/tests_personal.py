from contextlib import ExitStack
from datetime import timedelta
from unittest import mock

from django.test import override_settings
from rest_framework.test import APITestCase

from aicoach import coach as fox

from programs.models import (
    PersonalProgram, ProgramDay, WorkoutComment, WorkoutLog,
)
from programs.personal import alert_personal_gaps
from programs.tests import START, User, make

URL = '/api/coach/personal/'


def coach(name):
    user = make(name)
    user.role = User.Roles.COACH
    user.save()
    return user


class PersonalCase(APITestCase):
    """Two coaches, a client and a program of days."""

    def setUp(self):
        self.fox = coach('fox')
        self.wolf = coach('wolf')
        self.anna = make('anna')  # START is a Monday
        self.today = START + timedelta(days=2)  # Wednesday, day 3
        self.stack = ExitStack()
        for where in ('programs.views.local_today',
                      'programs.personal.local_today'):
            self.stack.enter_context(
                mock.patch(where, side_effect=lambda user: self.today))
        self.send = self.stack.enter_context(
            mock.patch('programs.personal.send_in_background'))
        self.addCleanup(self.stack.close)

    def as_(self, user):
        self.client.force_authenticate(user)

    def create(self, **extra):
        self.as_(self.fox)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(URL, {
                'email': 'ANNA@example.com', 'title': 'Сила',
                'starts_on': START.isoformat(), **extra}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()

    def write_days(self, slug, *days):
        self.as_(self.fox)
        for day in days:
            response = self.client.post(
                f'/api/admin/programs/{slug}/days/',
                {'day': day, 'title': f'День {day}', 'base': 'Присед 5×5'},
                format='json')
            self.assertEqual(response.status_code, 201, response.content)

    def states(self, slug):
        self.as_(self.anna)
        data = self.client.get(f'/api/programs/{slug}/').json()
        return {d['day']: d['state'] for d in data['days']}


class PersonalProgramTests(PersonalCase):
    def test_calendar(self):
        slug = self.create()['slug']
        self.write_days(slug, 1, 3, 5)
        rows = {
            d.day: d for d in ProgramDay.objects.filter(program__slug=slug)
        }
        WorkoutLog.objects.create(user=self.anna, done_on=START, day=rows[1])

        def post(days, action='move'):
            return self.client.post(
                f'{URL}{slug}/calendar/',
                {'start': START.isoformat(), 'action': action, 'days': days},
                format='json',
            )

        def move(n, to):
            return {'source': n, 'day': to, 'id': rows[n].pk}

        change = dict(day=3, id=rows[3].pk, original='Присед 5×5',
                      base='Присед 4×6')
        self.assertEqual(post([dict(change, day=1, id=rows[1].pk)],
                              'load').status_code, 409)
        self.assertEqual(post([dict(change, base='Другая тренировка')],
                              'load').status_code, 400)
        self.assertEqual(post([change], 'load').status_code, 200)
        rows[3].refresh_from_db()
        self.assertEqual(rows[3].base, 'Присед 4×6')
        self.assertEqual(post([change], 'load').status_code, 409)
        admin = f'/api/admin/programs/{slug}/'
        self.assertEqual(
            self.client.delete(admin + 'days/1/').status_code, 409
        )
        self.assertEqual(
            self.client.post(
                admin + 'import/',
                {
                    'days': [{'day': 4, 'title': 'Бег', 'base': '5 мин'}],
                    'replace': True,
                },
                format='json',
            ).status_code,
            409,
        )
        self.assertEqual(post([move(1, 2)]).status_code, 409)
        self.assertEqual(post([move(3, 5)]).status_code, 409)
        self.assertEqual(post([move(3, 5), move(5, 7)]).status_code, 200)
        self.assertEqual(post([move(5, 6)]).status_code, 409)
        day = {'day': 8, 'title': 'Тяга', 'base': '3×5'}
        self.assertEqual(
            post([day, dict(day, day=1)], 'publish').status_code, 409
        )
        self.assertEqual(post([day], 'publish').status_code, 200)
        self.assertEqual(post([day], 'publish').status_code, 409)
        self.assertEqual(ProgramDay.objects.get(pk=rows[1].pk).day, 1)
        self.as_(self.wolf)
        self.assertEqual(post([day], 'publish').status_code, 404)

    def test_assign_first_week(self):
        self.as_(self.fox)
        from coaching.models import CoachClient

        day = {'day': 1, 'title': 'Сила', 'base': 'Присед'}

        def assign(days):
            return self.client.post(URL + 'first-week/', {
                'client_id': self.anna.pk, 'starts_on': START.isoformat(),
                'first_week': days}, format='json')

        self.assertEqual(assign([day]).status_code, 400)
        CoachClient.objects.create(coach=self.fox, client=self.anna)
        for invalid in (
            [],
            [day, day],
            [dict(day, day=8)],
            [dict(day, base='')],
        ):
            self.assertEqual(assign(invalid).status_code, 400)
        result = assign([day, dict(day, day=7)])
        self.assertEqual(result.status_code, 201, result.content)
        self.assertEqual(set(self.states(result.json()['slug'])), {1, 7})

    """A coach writes a program for one client: open at once, no paying,
    not in the shop; they talk under each workout."""

    def test_a_coach_makes_one_for_a_client_by_email(self):
        data = self.create()
        self.assertEqual(data['client']['username'], 'anna')
        self.assertEqual(data['status'], 'active')
        self.assertEqual(self.send.call_args.args[0], self.anna)
        self.assertIn('Сила', self.send.call_args.args[1])
        # Not twice, not to another coach or a stranger's e-mail.
        self.as_(self.fox)
        self.assertEqual(self.client.post(URL, {'email': 'anna@example.com'},
                                          format='json').status_code, 400)
        self.assertEqual(self.client.post(URL, {'email': 'wolf@example.com'},
                                          format='json').status_code, 400)
        self.assertEqual(self.client.post(URL, {'email': 'x@example.com'},
                                          format='json').status_code, 400)
        # By id — only someone the coach already works with.
        self.as_(self.wolf)
        self.assertEqual(self.client.post(URL, {'client_id': self.anna.pk},
                                          format='json').status_code, 400)
        # Another coach may lead her training too.
        self.assertEqual(self.client.post(URL, {'email': 'anna@example.com'},
                                          format='json').status_code, 201)

    def test_kept_off_the_shelf_and_the_coachs_programs(self):
        slug = self.create()['slug']
        self.as_(self.anna)
        shelf = [p['program'] for p in self.client.get(
            '/api/programs/catalog/').json()]
        self.assertNotIn(slug, shelf)
        self.as_(self.fox)
        self.assertEqual(self.client.get('/api/staff/programs/').json(), [])
        self.assertEqual(self.client.get('/api/admin/programs/').json(), [])
        self.assertEqual([p['slug'] for p in self.client.get(URL).json()],
                         [slug])
        self.as_(self.wolf)
        self.assertEqual(self.client.get(f'{URL}{slug}/').status_code, 404)

    def test_day_by_day_or_the_whole_week(self):
        slug = self.create()['slug']
        self.write_days(slug, 1, 3, 5, 8)
        self.assertEqual(self.states(slug),
                         {1: 'open', 3: 'open', 5: 'later', 8: 'later'})
        self.as_(self.anna)
        mine = self.client.get('/api/programs/').json()[0]
        self.assertTrue(mine['paid'])
        self.assertEqual(mine['personal']['coach'], 'fox')
        self.assertEqual(self.client.get(
            f'/api/programs/{slug}/days/5/').status_code, 403)
        self.as_(self.fox)
        self.client.patch(f'{URL}{slug}/', {'opens': 'week'}, format='json')
        # To Sunday (day 7), not the next week.
        self.assertEqual(self.states(slug),
                         {1: 'open', 3: 'open', 5: 'open', 8: 'later'})
        day = self.client.get(f'/api/programs/{slug}/days/5/').json()
        self.assertTrue(day['single'])

    def test_delete_closed_personal_program(self):
        slug = self.create()['slug']
        url = f'{URL}{slug}/'
        self.write_days(slug, 1)
        payload = {'title': 'Сила'}
        self.assertEqual(self.client.delete(url, payload,
                                            format='json').status_code, 409)
        self.client.patch(url, {'status': 'closed'}, format='json')
        self.as_(self.wolf)
        self.assertEqual(self.client.delete(url, payload,
                                            format='json').status_code, 404)
        self.as_(self.fox)
        self.assertEqual(self.client.delete(url, payload,
                                            format='json').status_code, 204)
        self.assertFalse(PersonalProgram.objects.exists())

    def test_keep_personal_history(self):
        slug = self.create()['slug']
        url = f'{URL}{slug}/'
        self.write_days(slug, 1)
        day = ProgramDay.objects.get(program__slug=slug)
        WorkoutLog.objects.create(user=self.anna, day=day, done_on=START)
        self.client.patch(url, {'status': 'closed'}, format='json')
        res = self.client.delete(url, {'title': 'Сила'}, format='json')
        self.assertEqual(res.status_code, 409)
        self.assertTrue(WorkoutLog.objects.filter(day=day).exists())

    def test_pause_and_close(self):
        slug = self.create(opens='week')['slug']
        self.write_days(slug, 3, 4)
        self.as_(self.fox)
        with self.captureOnCommitCallbacks(execute=True):
            data = self.client.patch(f'{URL}{slug}/', {'status': 'paused'},
                                     format='json').json()
        self.assertEqual(data['paused_on'],
                         (self.today + timedelta(days=1)).isoformat())
        self.assertIn('паузу', self.send.call_args.args[1])
        # Today's stays open; nothing new from tomorrow.
        self.assertEqual(self.states(slug), {3: 'open', 4: 'paused'})
        self.as_(self.fox)
        self.client.patch(f'{URL}{slug}/', {'status': 'closed'},
                          format='json')
        self.as_(self.anna)
        self.assertEqual(self.client.get('/api/programs/').json(), [])
        response = self.client.get(f'/api/programs/{slug}/days/3/')
        self.assertEqual(response.json()['state'], 'closed')
        self.as_(self.fox)
        self.client.patch(f'{URL}{slug}/', {'status': 'active'},
                          format='json')
        self.assertEqual(self.states(slug), {3: 'open', 4: 'open'})

    def test_moving_the_start(self):
        slug = self.create()['slug']
        self.write_days(slug, 1)
        self.as_(self.fox)
        later = (self.today + timedelta(days=7)).isoformat()
        data = self.client.patch(f'{URL}{slug}/', {'starts_on': later},
                                 format='json').json()
        self.assertEqual(data['days'][0]['date'], later)
        self.assertEqual(self.states(slug), {1: 'later'})

    def test_exercise_feedback(self):
        slug = self.create()['slug']
        self.write_days(slug, 3, 5)
        path = f'/api/programs/{slug}/days/3/'
        self.as_(self.anna)
        attempt = dict(key='0-1', name='Присед', unit='повт', plan='4×6',
                       thread='q1', question='Какой вес?',
                       sets=[dict(kg=w, value=6, rpe=8)
                             for w in (60, 65, 70, 75)])
        for _ in range(2):
            res = self.client.put(path, dict(exercises=[attempt]),
                                  format='json')
            self.assertEqual(res.json()['log']['exercises'], [attempt])
        for bad in [{}, dict(attempt, sets=[{'value': 6}])]:
            self.assertEqual(self.client.put(path, dict(exercises=[bad]),
                                             format='json').status_code, 400)
        invalid = dict(attempt, sets=[dict(kg=-1, value=2, rpe=11)])
        self.assertEqual(self.client.put(path, dict(exercises=[invalid]),
                                         format='json').status_code, 400)
        reply = dict(thread='q1', text='Повтори 75 кг')
        self.assertEqual(self.client.post(path + 'comments/', reply,
                                          format='json').status_code, 403)
        self.as_(self.fox)

        def pending():
            data = self.client.get(f'{URL}{slug}/').json()
            row = next(d for d in data['days'] if d['day'] == 3)
            return row['waiting']

        self.assertTrue(pending())
        for _ in range(2):
            self.client.post(path + 'comments/', reply, format='json')
        self.assertFalse(pending())
        self.as_(self.anna)
        talk = self.client.get(path + 'comments/').json()
        self.assertEqual([c['thread'] for c in talk], ['q1'])
        for _ in range(2):
            self.client.post(path + 'comments/', dict(
                thread='q1', message_id='follow', text='На 7 повторов?'),
                format='json')
        self.as_(self.fox)
        self.assertTrue(pending())
        self.client.post(path + 'comments/', dict(
            thread='q1', message_id='next', text='Да'), format='json')
        self.assertFalse(pending())
        self.assertEqual(len(self.client.get(path + 'comments/').json()), 3)
        self.as_(self.anna)
        for _ in range(2):
            self.client.post(path + 'comments/', dict(
                text='Какой отдых?', message_id='rest'), format='json')
        self.as_(self.fox)
        self.assertEqual(pending(), 'Какой отдых?')
        self.client.post(path + 'comments/', dict(
            text='2 минуты', message_id='answer'), format='json')
        self.assertIsNone(pending())
        self.assertEqual(len(self.client.get(path + 'comments/').json()), 5)

    def test_the_talk_under_a_workout(self):
        slug = self.create()['slug']
        self.write_days(slug, 3, 5)
        path = f'/api/programs/{slug}/days/3/comments/'
        self.as_(self.anna)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(path, {'text': 'Тяжело на 5-м'},
                                        format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.send.call_args.args[0], self.fox)
        self.assertEqual(self.client.post(path, {'text': ' '},
                                          format='json').status_code, 400)
        # Not on a day that isn't open, not by a stranger.
        self.assertEqual(self.client.post(
            f'/api/programs/{slug}/days/5/comments/', {'text': 'x'},
            format='json').status_code, 403)
        self.as_(self.wolf)
        self.assertEqual(self.client.get(path).status_code, 403)
        # The coach sees it unread, opens it, answers.
        self.as_(self.fox)
        self.assertEqual(self.client.get(f'{URL}{slug}/').json()['unread'],
                         1)

        def awaiting():
            rows = self.client.get(URL).json()
            return next(p['awaiting_reply'] for p in rows
                        if p['slug'] == slug)

        talk = self.client.get(path).json()
        self.assertTrue(awaiting())
        self.assertEqual([(c['text'], c['role']) for c in talk],
                         [('Тяжело на 5-м', 'client')])
        self.assertEqual(self.client.get(f'{URL}{slug}/').json()['unread'],
                         0)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(path, {'text': 'Сбавь вес на 5 кг'},
                             format='json')
        self.assertEqual(self.send.call_args.args[0], self.anna)
        self.assertIn('/days/3', self.send.call_args.args[2][1])
        self.assertFalse(awaiting())
        self.as_(self.anna)
        mine = self.client.get('/api/programs/').json()[0]
        self.assertEqual(mine['personal']['unread'], 1)
        self.assertEqual(self.client.get(
            f'/api/programs/{slug}/days/3/').json()['comments'], 2)

    def test_no_comments_on_shop_programs(self):
        self.as_(self.anna)
        self.assertEqual(self.client.get(
            '/api/programs/hyrox/days/1/comments/').status_code, 404)

    def test_the_coach_hears_when_days_run_out(self):
        slug = self.create()['slug']
        self.send.reset_mock()
        self.send.return_value = True
        self.assertEqual(alert_personal_gaps(self.today), 1)
        self.assertIn('ещё нет тренировок', self.send.call_args.args[1])
        self.assertEqual(alert_personal_gaps(self.today), 0)  # once a day
        self.write_days(slug, 10)
        self.assertEqual(alert_personal_gaps(
            self.today + timedelta(days=1)), 0)
        PersonalProgram.objects.update(status='paused')
        self.assertEqual(alert_personal_gaps(
            self.today + timedelta(days=9)), 0)

    def test_the_morning_message(self):
        from programs.bot import workout_message

        slug = self.create()['slug']
        self.write_days(slug, 3)
        message = workout_message(self.anna, self.today)
        self.assertIn('от вашего тренера', message.text)
        self.assertEqual(message.button[1],
                         f'/more/online-programs/personal/{slug}/days/3')
        self.assertEqual(WorkoutComment.objects.count(), 0)
        self.assertEqual(ProgramDay.objects.filter(
            program__slug=slug).count(), 1)

    def test_fox_writes_dated_days_with_one_version(self):
        from aicoach.programs import system_for
        from programs.models import TrainingProgram

        slug = self.create()['slug']
        system = system_for(TrainingProgram.objects.get(slug=slug))
        self.assertIn(START.strftime('%d.%m.%Y'), system)
        self.assertIn('один вариант', system)
        self.assertIn('[Лист: …]', system)
        hyrox = system_for(TrainingProgram.objects.get(slug='hyrox'))
        self.assertNotIn('один вариант', hyrox)


class ShiftTests(PersonalCase):
    """«Сдвинуть план»: the client is ill, the rest of the plan waits."""

    def shift(self, slug, since, days, user=None):
        self.as_(user or self.fox)
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(f'{URL}{slug}/shift/', {
                'from': (START + timedelta(days=since - 1)).isoformat(),
                'days': days}, format='json')

    def days(self, slug):
        return dict(ProgramDay.objects.filter(program__slug=slug)
                    .values_list('title', 'day'))

    def test_the_rest_moves_and_the_past_stays(self):
        slug = self.create()['slug']
        self.write_days(slug, 1, 3, 5, 8, 10)
        row = ProgramDay.objects.get(program__slug=slug, day=5)
        WorkoutComment.objects.create(day=row, author=self.fox, text='!')
        self.send.reset_mock()
        response = self.shift(slug, 3, 7)
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data['moved'], 4)
        self.assertEqual([d['day'] for d in data['days']],
                         [1, 10, 12, 15, 17])
        self.assertEqual(self.days(slug)['День 5'], 12)
        self.assertEqual(data['days'][2]['comments'], 1)
        self.assertEqual(self.send.call_args.args[0], self.anna)
        # Something in between, then back on the plan.
        self.write_days(slug, 6)
        self.assertEqual(self.states(slug)[10], 'later')
        # And back as it was would hit nothing but the new one's place.
        self.assertEqual(self.shift(slug, 10, -4).status_code, 400)
        self.assertEqual(self.shift(slug, 10, -2).status_code, 200)
        self.assertEqual(self.days(slug)['День 3'], 8)

    def test_a_done_workout_stays(self):
        slug = self.create()['slug']
        self.write_days(slug, 1, 3, 5)
        WorkoutLog.objects.create(
            user=self.anna, done_on=self.today,
            day=ProgramDay.objects.get(program__slug=slug, day=3))
        self.assertEqual(self.shift(slug, 3, 7).json()['moved'], 1)
        self.assertEqual(self.days(slug),
                         {'День 1': 1, 'День 3': 3, 'День 5': 12})

    def test_refusals(self):
        slug = self.create()['slug']
        self.write_days(slug, 1, 3)
        for since, days in ((3, 0), (3, 'x'), (9, 7), (1, -1), (3, -2),
                            (3, 730)):
            self.assertEqual(self.shift(slug, since, days).status_code, 400,
                             (since, days))
        self.assertEqual(self.days(slug), {'День 1': 1, 'День 3': 3})
        self.assertEqual(self.shift(slug, 3, 7, self.wolf).status_code, 404)
        self.assertEqual(self.shift(slug, 3, 7, self.anna).status_code, 403)


@override_settings(AI_PROVIDER='fake')
class AssistTests(PersonalCase):
    """«Фокс в редакторе»: the client's past days for the app's checks,
    and Фокс's word on a day."""

    def test_history_and_ask(self):
        slug = self.create()['slug']
        self.write_days(slug, 1, 2)
        day = ProgramDay.objects.get(program__slug=slug, day=1)
        WorkoutLog.objects.create(user=self.anna, day=day, done_on=START,
                                  effort=8, note='болит колено')
        self.as_(self.fox)
        url = f'/api/admin/programs/{slug}/assist/'
        data = self.client.get(f'{url}?day=3').json()
        self.assertEqual(data['client'], 'anna')
        self.assertEqual([d['day'] for d in data['days']], [1, 2])
        self.assertEqual(data['days'][0]['log']['effort'], 8)
        self.assertNotIn('note', data['days'][0]['log'])
        with mock.patch('aicoach.coach.complete', wraps=fox.complete) as c:
            answer = self.client.post(url, {
                'day': 3, 'title': 'Сила', 'text': 'Присед 5×5 80 кг',
            }, format='json')
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(answer.json()['points'][0]['fix'],
                         'Присед 5×5 75 кг')
        sent = c.call_args.args[3][0]['content']
        self.assertIn('тяжесть клиента 8', sent)
        self.assertNotIn('колено', sent)
        week = self.client.post(url, {'day': 8, 'kind': 'week'},
                                format='json').json()
        self.assertIn('# День', week['text'])
        # Another coach's client: no.
        self.as_(self.wolf)
        self.assertEqual(self.client.get(f'{url}?day=3').status_code, 403)

    def test_unified_history(self):
        from coaching.models import CoachClient
        from programs.models import OwnWorkout, TrainingProgram
        from aicoach.assist import review_input
        import json

        slug = self.create()['slug']
        self.write_days(slug, 1)
        program = TrainingProgram.objects.get(slug=slug)
        other = TrainingProgram.objects.create(
            title='HYROX', slug='otherdemo'
        )
        d = ProgramDay.objects.create(
            program=other, day=1, title='Сани', base='private'
        )
        on = START - timedelta(days=27)
        WorkoutLog.objects.create(
            user=self.anna, day=d, done_on=on, effort=8
        )
        WorkoutLog.objects.create(
            user=self.anna, day=program.days.get(), done_on=START
        )
        for when, done in [
            (on, True),
            (START, False),
            (on - timedelta(days=1), True),
            (START + timedelta(days=1), True),
        ]:
            OwnWorkout.objects.create(
                user=self.anna,
                done_on=when,
                done=done,
                title='Бег',
                result='5 км',
                note='private',
            )
        url = f'/api/admin/programs/{slug}/assist/?day=2'
        CoachClient.objects.filter(client=self.anna).delete()
        self.assertEqual(len(self.client.get(url).json()['days']), 1)
        CoachClient.objects.create(client=self.anna, coach=self.fox)
        rows = self.client.get(url).json()['days']
        self.assertEqual(
            [r['source'] for r in rows], ['subscription', 'own', 'personal']
        )
        data = review_input(
            program, 2, [{'day': 2, 'base': 'Присед'}], self.fox
        )
        self.assertNotIn('private', data)
        self.assertEqual(len(json.loads(data)['existing']), 3)
        self.assertEqual(
            json.loads(data)['completed_by_week_oldest_first'], [2, 0, 0, 1]
        )
        self.assertEqual(json.loads(data)['completed_total'], 3)
        self.assertEqual(json.loads(data)['target_completed'], 1)
        self.assertEqual(json.loads(data)['additional_completed'], 2)
        url = '/api/coach/personal/first-week/load/'
        args = {
            'start': str(START + timedelta(days=1)),
            'client_id': self.anna.pk,
        }
        self.assertEqual(len(self.client.post(url, args).json()['days']), 3)
        self.as_(self.wolf)
        self.assertEqual(self.client.post(url, args).status_code, 403)


class TermTests(PersonalCase):
    def test_limit_week_and_renew(self):
        slug = self.create(opens='week', access_until=str(self.today),
                           reminder_days=5)['slug']
        self.write_days(slug, 1, 3, 5)
        self.assertEqual(self.states(slug), {1: 'open', 3: 'open', 5: 'later'})
        url = f'/api/programs/{slug}/days/3/'
        self.assertEqual(self.client.put(url, {'version': 'base'},
                                         format='json').status_code, 200)
        self.today += timedelta(days=1)
        self.assertEqual(self.states(slug), {1: 'closed', 3: 'open',
                                             5: 'closed'})
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.delete(url).status_code, 403)
        self.as_(self.fox)
        response = self.client.patch(URL + slug + '/', {
            'access_until': str(self.today + timedelta(days=8))},
            format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.states(slug)[5], 'open')
        self.assertEqual(WorkoutLog.objects.count(), 1)

    def test_dates_and_reminders(self):
        from programs.personal import alert_personal_terms

        slug = self.create(access_until=str(self.today + timedelta(days=5)),
                           reminder_days=5, auto_close=False)['slug']
        self.write_days(slug, 1)
        for data in [{'access_until': str(START - timedelta(days=1))},
                     {'reminder_days': -1}, {'auto_close': 'false'}]:
            self.assertEqual(self.client.patch(URL + slug + '/', data,
                                               format='json').status_code, 400)
        self.send.return_value = True
        self.assertEqual(alert_personal_terms(), 1)
        self.assertEqual(alert_personal_terms(), 0)
        self.today += timedelta(days=6)
        self.assertEqual(self.states(slug)[1], 'open')

    def test_future_week(self):
        slug = self.create(starts_on=str(self.today + timedelta(days=1)),
                           opens='week')['slug']
        self.write_days(slug, 1)
        self.assertEqual(self.states(slug)[1], 'later')
