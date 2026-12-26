from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APITestCase

from activity.models import ActivityDay
from programs.models import (
    OwnWorkout, ProgramDay, ProgramEnrollment, TrainingProgram, WorkoutLog,
)
from training.models import FoodDiary

from .data import (
    medal_data,
    build, date_label, options, result_rows, summary_lines, week_range,
)

User = get_user_model()
TODAY = date(2026, 12, 3)  # a Thursday
PNG = b'\x89PNG fake'


def make_user(name='anna'):
    return User.objects.create_user(
        username=name, email=f'{name}@example.com',
        password='Str0ng-pass-123', gender=User.Gender.FEMALE,
    )


def food(user, day, calories=1840, protein=142, weight=0):
    return FoodDiary.objects.create(
        user=user, date=day, calories_actual=calories, calories_target=1900,
        protein_actual=protein, protein_target=140, fat_actual=58,
        fat_target=60, carbohydrate_actual=184, carbohydrate_target=190,
        fiber_actual=18, fiber_target=25, sugar_actual=30, sugar_target=50,
        weight_actual=weight, weight_target=75,
    )


class DataTests(TestCase):

    def setUp(self):
        self.anna = make_user()

    def test_device_formats(self):
        from datetime import datetime, timezone

        from checkins.models import WhoopNight
        from programs.models import WhoopLink

        WhoopLink.objects.create(user=self.anna, member=400)
        WhoopNight.objects.create(
            user=self.anna, sleep_id='test', recovery=72, hrv=105,
            wake=datetime(2026, 12, 3, 10, tzinfo=timezone.utc))
        dates = options(self.anna, TODAY)['wearable']
        self.assertEqual(dates[0]['variants'], [32, 34])
        card = build(self.anna, 32, {}, TODAY)
        self.assertEqual(card['recovery'], 72)
        self.assertNotIn('hrv', card)
        self.assertIsNone(build(self.anna, 43, {}, TODAY))
        self.assertIsNone(build(make_user('other'), 32, {}, TODAY))
        self.assertIsNone(build(self.anna, 32, {'date': '2026-12-02'}, TODAY))

    def test_more_formats(self):
        food(self.anna, TODAY)
        for variant in (44, 46, 47):
            self.assertEqual(build(self.anna, variant, {}, TODAY)['variant'],
                             variant)
        self.assertIsNone(build(self.anna, 45, {}, TODAY))

    def test_private_selection(self):
        lift = dict(name='Жим', unit='повт', sets=[dict(kg=70, value=6)])
        item = OwnWorkout.objects.create(
            user=self.anna, done_on=TODAY, kind='run', title='Секрет',
            done=True, minutes=45, effort=7, exercises=[lift])
        OwnWorkout.objects.create(user=self.anna, done_on=TODAY,
                                  done=True, kind='run', title='Второе')
        params = dict(sessions=f's{item.pk}', hidden='1')
        cards = [build(self.anna, n, params, TODAY) for n in range(26, 30)]
        for card in cards:
            self.assertEqual(card['count'], 1)
            for text in ('Секрет', 'Второе', 'Жим'):
                self.assertNotIn(text, str(card))
        self.assertEqual(cards[1]['load'], 315)
        self.assertEqual(cards[2]['volume'], 420)
        self.assertEqual(cards[3]['kg'], 70)
        with self.assertRaises(ValueError):
            build(make_user('other'), 26, params, TODAY)
        with self.assertRaises(ValueError):
            build(self.anna, 26, dict(sessions='s999999'), TODAY)

    def test_comparable_lift(self):
        def session(days, kg, reps, name='Жим'):
            row = dict(name=name, unit='повт', sets=[dict(kg=kg, value=reps)])
            OwnWorkout.objects.create(
                user=self.anna, done_on=TODAY - timedelta(days=days),
                kind='run', done=True, exercises=[row])
        session(0, 75, 8)
        session(8, 70, 8)
        session(10, 85, 6)
        session(12, 150, 8, 'Присед')
        session(40, 90, 8)
        result = build(self.anna, 29, {}, TODAY)
        self.assertEqual((result['kg'], result['previous']), (75, 70))

    def test_missing_results(self):
        OwnWorkout.objects.create(user=self.anna, done_on=TODAY, done=True,
                                  kind='run', minutes=45)
        for n in (27, 28, 29):
            self.assertIsNone(build(self.anna, n, {}, TODAY))

    def test_all_completed_training_in_a_week(self):
        def own(user, when, done=True):
            OwnWorkout.objects.create(user=user, done_on=when,
                                      done=done, kind='run')
        own(self.anna, TODAY)
        own(self.anna, TODAY, False)
        own(self.anna, TODAY + timedelta(days=1))
        own(make_user('bob'), TODAY)
        self.assertTrue(options(self.anna, TODAY)['training'])
        program = TrainingProgram.objects.get(slug='hyrox')
        day = ProgramDay.objects.create(program=program, day=1,
                                        title='Сила', base='x')
        WorkoutLog.objects.create(user=self.anna, day=day, done_on=TODAY)
        data = build(self.anna, 26, {}, TODAY)
        self.assertEqual(data['count'], 2)
        self.assertEqual(data['rows'][0]['titles'], ['Сила', 'Бег'])
        self.assertIsNone(build(self.anna, 26, {}, TODAY - timedelta(days=7)))

    def test_a_day_of_food(self):
        for back in range(3):
            food(self.anna, TODAY - timedelta(days=back))
        data = build(self.anna, 1, {'date': TODAY.isoformat()}, TODAY)
        self.assertEqual(data['date'], '3 декабря')
        self.assertEqual(data['calories'], 1840)
        self.assertEqual(data['targets']['protein'], 140)
        self.assertEqual(data['streak'], 3)
        self.assertEqual(data['streakWord'], 'дня')
        self.assertEqual(data['variant'], 1)

    def test_energy_needs_calories_burned(self):
        food(self.anna, TODAY)
        self.assertIsNone(build(self.anna, 2, {}, TODAY))
        ActivityDay.objects.create(user=self.anna, date=TODAY,
                                   calories_burned=2410)
        data = build(self.anna, 2, {}, TODAY)
        self.assertEqual(data['balance'], 1840 - 2410)

    def test_no_food_nothing_to_share(self):
        self.assertIsNone(build(self.anna, 3, {}, TODAY))

    def test_a_week(self):
        monday = date(2026, 11, 30)
        for i, calories in enumerate((1800, 1850, 2400)):
            food(self.anna, monday + timedelta(days=i), calories=calories,
                 weight=80 - i * 0.2)
        food(self.anna, monday - timedelta(days=3), weight=81)
        data = build(self.anna, 4, {'date': '2026-12-02'}, TODAY)
        self.assertEqual(data['range'], '30 ноября – 6 декабря')
        self.assertEqual([d['calories'] for d in data['days']][:4],
                         [1800, 1850, 2400, 0])
        self.assertEqual(data['logged'], 3)
        self.assertEqual(data['inNorm'], 2)  # 2400 is over 1900
        self.assertEqual(data['weightChange'], -1.2)
        self.assertEqual([d['norm'] for d in data['days']][:4],
                         [True, True, False, None])
        self.assertEqual((data['fat'], data['targets']['carbs']), (58, 190))
        for variant in (13, 14, 15):
            self.assertEqual(
                build(self.anna, variant, {'date': '2026-12-02'},
                      TODAY)['variant'], variant)

    def test_a_week_typed_in_by_hand(self):
        # «Еда за день» takes calories alone: fat and carbs stay empty
        monday = date(2026, 11, 30)
        food(self.anna, monday)
        FoodDiary.objects.create(
            user=self.anna, date=monday + timedelta(days=1),
            calories_actual=1500, protein_actual=90)
        data = build(self.anna, 4, {'date': '2026-12-01'}, TODAY)
        self.assertEqual(data['logged'], 2)
        self.assertEqual((data['fat'], data['carbs']), (58, 184))
        self.assertIsNotNone(options(self.anna, date(2026, 12, 2)))
        for variant in (1, 3, 11, 12):  # 2 needs the calories burned
            day = build(self.anna, variant, {'date': '2026-12-01'}, TODAY)
            self.assertEqual((day['fat'], day['carbs']), (0, 0))
        for variant in (5, 13, 14, 15):
            build(self.anna, variant, {'date': '2026-12-01'}, TODAY)

    def test_weight_over_weeks(self):
        for back, weight in ((40, 86.0), (30, 84.0), (1, 82.5)):
            food(self.anna, TODAY - timedelta(days=back), weight=weight)
        data = build(self.anna, 6, {'weeks': '6'}, TODAY)
        self.assertEqual(data['period'], '6 недель')
        self.assertEqual((data['start'], data['end']), (86.0, 82.5))
        self.assertEqual(data['change'], -3.5)
        self.assertNotIn('workouts', data)
        self.assertEqual(data['perWeek'], -0.7)  # weeks 0 and 5
        self.assertIsNone(build(self.anna, 6, {'weeks': '3'}, TODAY))
        with self.assertRaises(ValueError):
            build(self.anna, 7, {'weeks': '5'}, TODAY)

    def test_a_workout_and_the_program(self):
        program = TrainingProgram.objects.get(slug='hyrox')
        days = [ProgramDay.objects.create(program=program, day=n,
                                          title=f'День {n}', base='x')
                for n in (1, 2, 4)]
        ProgramEnrollment.objects.create(
            user=self.anna, program=program,
            started_on=TODAY - timedelta(days=2))
        WorkoutLog.objects.create(user=self.anna, day=days[0],
                                  done_on=TODAY - timedelta(days=2),
                                  result='42:18', feel=4)
        WorkoutLog.objects.create(
            user=self.anna, day=days[1], done_on=TODAY - timedelta(days=1),
            result='Присед: 100 кг; Гребля 2000 м: 7:41; Разминка')
        data = build(self.anna, 8, {}, TODAY)  # the latest log
        self.assertEqual((data['day'], data['total']), (2, 4))
        self.assertEqual(data['hero'], '✓')
        for variant in (30, 31):
            card = build(self.anna, variant, {}, TODAY)
            self.assertEqual(card['hero'], '✓')
            self.assertEqual(card['day'], 2)
        self.assertEqual(data['rows'], [['Присед', '100 кг'],
                                        ['Гребля 2000 м', '7:41'],
                                        ['Разминка', '']])
        self.assertNotIn('burned', data)
        first = build(self.anna, 9, {'program': 'hyrox', 'day': '1'}, TODAY)
        self.assertEqual((first['hero'], first['feel']), ('42:18', '4/5'))
        week = build(self.anna, 16, {'program': 'hyrox', 'day': '1'}, TODAY)
        self.assertEqual(
            [(r['day'], r['done'], r['result'], r['current'])
             for r in week['rows']],
            [(1, True, '42:18', True), (2, True, '', False),
             (4, False, '', False)])
        progress = build(self.anna, 17, {'program': 'hyrox'}, TODAY)
        self.assertEqual((progress['day'], progress['done'],
                          progress['planned'], progress['percent']),
                         (2, 2, 3, 67))
        program_data = build(self.anna, 10, {'program': 'hyrox'}, TODAY)
        self.assertFalse(program_data['finished'])
        self.assertEqual(program_data['day'], 3)
        self.assertEqual(program_data['workouts'], 2)
        self.assertEqual(program_data['percent'], 100)  # days 1 and 2 due
        self.assertNotIn('burned', program_data)
        found = options(self.anna, TODAY)
        self.assertEqual([(d['day'], d['done'], d['label'])
                          for d in found['programs'][0]['days']],
                         [(2, True, 'Вчера'), (1, True, 'вт, 1 декабря')])
        self.assertEqual(found['reason']['params'],
                         {'program': 'hyrox', 'day': 2})

    def test_what_the_workout_was(self):
        program = TrainingProgram.objects.get(slug='hyrox')
        ProgramDay.objects.create(
            program=program, day=1, title='Бег и сани',
            base='## Основная часть\n5 раундов:\n• 1 км бег\n• 20 бёрпи')
        day2 = ProgramDay.objects.create(program=program, day=2,
                                         title='Сила', base='• Присед',
                                         hard='• Присед 100 кг')
        ProgramEnrollment.objects.create(
            user=self.anna, program=program,
            started_on=TODAY - timedelta(days=1))
        # Not done yet: what it is, without a result.
        data = build(self.anna, 18, {'program': 'hyrox', 'day': '1'}, TODAY)
        self.assertEqual((data['title'], data['date'], data['done']),
                         ('Бег и сани', '2 декабря', False))
        self.assertEqual(data['sections'], [{
            'title': 'Основная часть',
            'lines': [['head', '5 раундов'], ['item', '1 км бег'],
                      ['item', '20 бёрпи']]}])
        self.assertIsNone(build(self.anna, 8, {'program': 'hyrox',
                                               'day': '1'}, TODAY))
        # Done at the hard level: that text and the result.
        WorkoutLog.objects.create(user=self.anna, day=day2, done_on=TODAY,
                                  level='hard', result='5×5')
        data = build(self.anna, 18, {'program': 'hyrox', 'day': '2'}, TODAY)
        self.assertEqual(data['sections'][0]['lines'],
                         [['item', 'Присед 100 кг']])
        self.assertEqual((data['done'], data['result'], data['level']),
                         (True, '5×5', 'сложный'))
        self.assertEqual(len(build(self.anna, 16, {'program': 'hyrox',
                                                   'day': '1'},
                                   TODAY)['rows']), 2)

    def test_someone_elses_log_is_not_shared(self):
        program = TrainingProgram.objects.get(slug='hyrox')
        day = ProgramDay.objects.create(program=program, day=1, title='Д',
                                        base='x')
        log = WorkoutLog.objects.create(user=make_user('bob'), day=day,
                                        done_on=TODAY)
        self.assertIsNone(build(self.anna, 8, {'log': str(log.pk)}, TODAY))
        self.assertIsNone(build(self.anna, 16, {'program': 'hyrox'}, TODAY))

    def test_options(self):
        food(self.anna, TODAY)
        food(self.anna, TODAY - timedelta(days=1))
        found = options(self.anna, TODAY)
        self.assertEqual([d['label'] for d in found['days']],
                         ['Сегодня', 'Вчера'])
        self.assertEqual(found['weeks'][0]['label'], 'Эта неделя')
        self.assertEqual(found['weight'], [])
        self.assertIsNone(found['reason'])
        self.assertIsNone(found['streak'])
        food(self.anna, TODAY - timedelta(days=2))
        pair = options(self.anna, TODAY)['streak']
        self.assertEqual(pair, {'days': 2, 'date': '2026-12-02',
                                'label': '2 дня'})
        sticker = build(self.anna, 19, {'date': pair['date']}, TODAY)
        self.assertEqual(sticker['streak'], 2)
        food(self.anna, TODAY - timedelta(days=3))
        reason = options(self.anna, TODAY)['reason']
        self.assertEqual(reason['title'], '🔥 3 дня подряд в норме')
        self.assertEqual(reason['variant'], 19)

    def test_evening_sticker_and_default_cutoff(self):
        for n in range(1, 31):
            food(self.anna, TODAY - timedelta(days=n - 1))
            if n in (7, 14, 30):
                params = {'date': TODAY.isoformat()}
                for when in (TODAY, TODAY + timedelta(days=1)):
                    card = build(self.anna, 19, params, when)
                    self.assertEqual(card['streak'], n)
                    self.assertEqual(card['date'], params['date'])
                self.assertEqual(
                    build(self.anna, 19, {}, TODAY)['streak'], n - 1
                )

    def test_streak(self):
        self.assertIsNone(build(self.anna, 19, {}, TODAY))
        for back in range(1, 15):  # 14 days up to yesterday
            food(self.anna, TODAY - timedelta(days=back))
        data = build(self.anna, 20, {}, TODAY)
        self.assertEqual(data['streak'], 14)
        self.assertEqual(data['streakWord'], 'дней')
        self.assertEqual(data['range'], '19 ноября – 2 декабря')
        self.assertEqual(data['variant'], 20)
        # A milestone beats the week's invite.
        reason = options(self.anna, TODAY)['reason']
        self.assertEqual(reason['variant'], 19)
        self.assertEqual(reason['params'], {'date': '2026-12-02'})

    def test_helpers(self):
        self.assertEqual(week_range(date(2026, 11, 23)), '23–29 ноября')
        self.assertEqual(result_rows('5 раундов'), [['5 раундов', '']])
        self.assertEqual(date_label(TODAY - timedelta(days=3), TODAY),
                         'пн, 30 ноября')
        long = '## Разминка\n' + '• a\n' * 4 + '## Основная часть\n' + (
            '• b\n' * 12) + '## Заминка\n• c'
        shown = summary_lines(long)
        self.assertEqual([s['title'] for s in shown], ['Основная часть'])
        self.assertEqual(len(shown[0]['lines']), 12)

    def test_workout_summary_keeps_every_part(self):
        text = (
            '## Разминка\n2 сета:\n- a\n- b\n'
            '## Рывок\nА. 2:30х5 сетов:\n' + '- рывок\n' * 9
            + '*1й-3й сеты: 60-65%\n\n'
            '## Меткон\n4:00х5 сетов:\n- 18/12 кал байк\n- 15 подносов\n'
            '*цель:\n- байк до 1 мин\n\n'
            '*упрощенная версия:\n4:00х5 сетов:\n- 15/10 кал байк\n\n'
            'Опциональная работа:\n\n3 сета:\n- 10 подтягиваний\n'
            '## Кондиция\n18 сетов: 0:45 работа/0:30 отдых\n\n'
            'А: максимум кал на гребле\nБ: максимум берпи\n')
        shown = summary_lines(text)
        self.assertEqual([s['title'] for s in shown],
                         ['Рывок', 'Меткон', 'Кондиция'])
        self.assertEqual(shown[1]['lines'], [
            ['head', '4:00х5 сетов'], ['item', '18/12 кал байк'],
            ['item', '15 подносов']])
        self.assertEqual(shown[2]['lines'][0],
                         ['head', '18 сетов · 0:45 работа/0:30 отдых'])
        self.assertEqual(shown[2]['lines'][1],
                         ['item', 'А: максимум кал на гребле'])
        self.assertTrue(shown[0]['lines'][-1][1].endswith(' …'))


@mock.patch('share.views.local_today', lambda user: TODAY)
@mock.patch('share.views.render', lambda data: PNG)
class ViewTests(APITestCase):

    def setUp(self):
        self.anna = make_user()
        food(self.anna, TODAY)
        self.client.force_authenticate(self.anna)

    def test_compact_background_in_signed_download(self):
        params = {'variant': 51, 'surface': 'mist'}
        with mock.patch('share.views.render', return_value=PNG) as render:
            self.client.get('/api/share/image/', params)
            preview = render.call_args.args[0]
            self.assertEqual(preview['surface'], 'mist')
            self.assertEqual(preview['variant'], 51)
            url = self.client.post('/api/share/link/', params).json()['url']
            self.client.force_authenticate(None)
            self.assertEqual(self.client.get(url).status_code, 200)
            self.assertEqual(render.call_args.args[0], preview)

    def test_compact_requires_same_data(self):
        for variant in (2, 52):
            response = self.client.get('/api/share/image/', {
                'variant': variant})
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.client.get(
            '/api/share/image/?variant=101').status_code, 400)

    def test_preview_matches_download(self):
        pic = self.client.get('/api/share/image/?variant=1')
        for token, code in [(pic['X-BFN-Preview'], 200), ('stale', 409)]:
            link = self.client.post('/api/share/link/', {
                'variant': 1, 'preview': token}, format='json')
            self.assertEqual(self.client.get(link.data['url']).status_code,
                             code)

    def test_the_picture(self):
        response = self.client.get('/api/share/image/?variant=1')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'image/png')
        self.assertEqual(response.content, PNG)

    def test_nothing_to_show_or_a_wrong_variant(self):
        self.assertEqual(self.client.get(
            '/api/share/image/?variant=2').status_code, 404)
        self.assertEqual(self.client.get(
            '/api/share/image/?variant=21').status_code, 400)

    def test_a_medal(self):
        for medal, code in (('sp-run-25', 200), ('goal', 200),
                            ('sp-chess-5', 400), ('<b>', 400), ('', 400)):
            with self.subTest(medal):
                self.assertEqual(self.client.get(
                    '/api/share/image/', {'variant': 25, 'medal': medal},
                ).status_code, code)
        self.assertEqual(
            medal_data({'medal': 'wo-10', 'date': '2026-12-02'}),
            {'medal': 'wo-10', 'date': '2 декабря 2026'})

    def test_the_link_works_without_signing_in(self):
        url = self.client.post('/api/share/link/', {'variant': 3},
                               format='json').json()['url']
        self.client.force_authenticate(None)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment', response['Content-Disposition'])
        self.assertEqual(self.client.get(
            '/api/share/file/forged/').status_code, 410)

    def test_send_to_the_chat(self):
        from tgbot.models import TelegramAccount

        self.assertEqual(self.client.post(
            '/api/share/send/', {'variant': 1}, format='json').status_code,
            409)
        TelegramAccount.objects.create(user=self.anna, telegram_id=42)
        with mock.patch('tgbot.telegram_api.send_document',
                        return_value='sent') as send:
            response = self.client.post('/api/share/send/', {'variant': 1},
                                        format='json')
        self.assertEqual(response.status_code, 200)
        chat, png, name, _ = send.call_args.args
        self.assertEqual((chat, png, name), (42, PNG, 'blackfox-1.png'))

    def test_options(self):
        response = self.client.get('/api/share/options/')
        self.assertEqual(response.json()['days'][0]['label'], 'Сегодня')


class PersonalStickerTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.run = OwnWorkout.objects.create(
            user=self.user, done_on=TODAY, done=True, minutes=36,
            title='Бег', note='Разминка\nБег 5 км', result='5 км')
        self.plan = OwnWorkout.objects.create(
            user=self.user, done_on=TODAY, title='Силовая')
        self.params = {'program': ':own', 'day': str(self.run.pk)}

    def test_formats(self):
        for base in (8, 9, 10, 16, 17, 18, 30, 31, 50):
            for variant in (base, base + 50):
                card = build(self.user, variant, self.params, TODAY)
                self.assertEqual(card['variant'], variant)
                self.assertTrue(card['own'])
        self.assertEqual(build(self.user, 8, self.params, TODAY)['hero'],
                         '5 км')
        self.assertEqual(build(self.user, 17, self.params, TODAY)['percent'],
                         50)
        self.assertTrue(build(self.user, 18, self.params, TODAY)['sections'])

    def test_identity(self):
        other = make_user('other')
        self.assertIsNone(build(other, 8, self.params, TODAY))
        self.params['day'] = str(self.plan.pk)
        self.assertIsNone(build(self.user, 58, self.params, TODAY))
        self.assertIsNone(build(self.user, 10, self.params, TODAY))
        self.assertEqual(build(self.user, 18, self.params, TODAY)['title'],
                         'Силовая')
        self.plan.delete()
        self.assertIsNone(build(self.user, 18, self.params, TODAY))

    def test_edit_and_remove(self):
        def choices():
            return options(self.user, TODAY)['programs'][-1]['days']

        self.assertEqual(len(choices()), 2)
        self.run.title = 'Присед'
        self.run.note = ''
        self.run.exercises = [{'name': 'Присед', 'unit': 'повт',
                               'sets': [{'kg': 50, 'value': 8}]}]
        self.run.save()
        self.assertIn('Присед', choices()[1]['label'])
        card = build(self.user, 18, self.params, TODAY)
        self.assertIn('8 повт × 50 кг', str(card['sections']))
        self.run.delete()
        self.assertEqual(len(choices()), 1)
        self.assertIsNone(build(self.user, 8, self.params, TODAY))

    def test_device_stickers(self):
        from django.utils import timezone
        from programs.models import DeviceSession

        now = timezone.now()
        sensor = DeviceSession.objects.create(
            user=self.user, source='whoop', external_id='test',
            started=now - timedelta(minutes=28), ended=now, own=self.run,
            reviewed_at=now, metrics={'strain': 7.4, 'z1': 1311, 'raw': 9})
        params = dict(self.params, sensor=str(sensor.pk))
        for v in (8, 18, 58, 68):
            card = build(self.user, v, params, TODAY)
            self.assertEqual(card['sensor'], dict(
                name='WHOOP', minutes=28, strain=7.4, z1=1311))
        self.assertNotIn('sensor', build(self.user, 8, self.params, TODAY))
        sensor.own = None
        sensor.save()
        self.assertIsNone(build(self.user, 8, params, TODAY))
