from datetime import date, timedelta
from unittest import mock

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from aicoach import coach, context, dynamics
from aicoach.models import (
    AiHandoff, AiMemory, AiMessage, AiPlan, AiSummary, AiUsage)
from aicoach.providers import OpenAIProvider, ProviderError
from coaching.models import CoachClient, DayComment
from questionnaire.models import Questionnaire
from training.models import FoodDiary, Project
from users.models import User


def make_user(name, role=User.Roles.USER, first=''):
    return User.objects.create_user(
        username=name, email=f'{name}@example.com', first_name=first,
        password='Str0ng-pass-123', role=role, gender='female')


def diary(user, day, protein=68):
    FoodDiary.objects.create(
        user=user, date=day, calories_actual=1690, calories_target=1800,
        protein_actual=protein, protein_target=120, fat_actual=60,
        fat_target=60, carbohydrate_actual=180, carbohydrate_target=190,
        fiber_actual=20, fiber_target=25, sugar_actual=30, sugar_target=50)


@override_settings(AI_PROVIDER='fake', AI_BETA_USERS='',
                   AI_LIMITS='free:3,program:6,coach:10')
class BlackTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.coach = make_user('anna_coach', User.Roles.COACH, 'Анна')
        self.maria = make_user('maria', first='Мария')
        CoachClient.objects.create(coach=self.coach, client=self.maria)
        Project.objects.create(
            user=self.maria, coach=self.coach, start_date=date.today(),
            start_weight=66, target_weight=62, target_calories=1800,
            target_carbohydrate=190, target_fat=60, target_fiber=25,
            target_protein=120, target_sugar=50)
        today = coach.today_of(self.maria)
        for n in range(1, 6):
            diary(self.maria, today - timedelta(days=n))
        self.client.force_authenticate(self.maria)

    def test_off_hides_black(self):
        with override_settings(AI_PROVIDER=''):
            self.assertEqual(self.client.get('/api/ai/').status_code, 404)
            me = self.client.get('/api/users/me/').json()
            self.assertFalse(me['ai_coach'])
        self.assertTrue(self.client.get('/api/users/me/').json()['ai_coach'])

    def test_only_clients_and_beta(self):
        self.client.force_authenticate(self.coach)
        self.assertEqual(self.client.get('/api/ai/').status_code, 404)
        self.client.force_authenticate(self.maria)
        with override_settings(AI_BETA_USERS='someone@example.com'):
            self.assertEqual(self.client.get('/api/ai/').status_code, 404)
        with override_settings(AI_BETA_USERS='Someone, MARIA'):
            self.assertEqual(self.client.get('/api/ai/').status_code, 200)

    def opener_on(self, day):
        # Align the diary with the requested local day, regardless of CI time.
        FoodDiary.objects.filter(user=self.maria).delete()
        for n in range(1, 6):
            diary(self.maria, day - timedelta(days=n))
        clock = mock.patch.object(coach, 'today_of', return_value=day)
        clock.start()
        self.addCleanup(clock.stop)

    def test_monday_opener_without_weigh_ins(self):
        self.opener_on(date(2026, 12, 21))
        first = self.client.get('/api/ai/').json()['messages']
        self.assertEqual(len(first), 1)
        self.assertIn('Мало данных', first[0]['text'])
        self.assertEqual(
            len(self.client.get('/api/ai/').json()['messages']), 1
        )

    def test_writes_first_once_a_day(self):
        self.opener_on(date(2026, 12, 22))
        data = self.client.get('/api/ai/').json()
        self.assertEqual(len(data['messages']), 1)
        first = data['messages'][0]
        self.assertEqual(first['role'], 'coach')
        self.assertIn('Мария', first['text'])
        self.assertIn('68 из 120', first['text'])
        self.assertTrue(first['chips'])
        self.assertEqual(data['left'], coach.DAILY_LIMIT)
        self.assertEqual(data['insight']['topic'], 'protein')
        self.assertTrue(data['has_coach'])
        self.assertEqual(len(self.client.get('/api/ai/').json()['messages']),
                         1)

    def test_answers_and_counts_down(self):
        response = self.client.post('/api/ai/messages/',
                                    {'text': 'Чем добрать белок?'})
        self.assertEqual(response.status_code, 201)
        self.assertIn('52 г', response.json()['message']['text'])
        self.assertEqual(response.json()['left'], coach.DAILY_LIMIT - 1)
        self.assertEqual(self.client.post('/api/ai/messages/', {
            'text': ' '}).status_code, 400)

    def test_daily_limit(self):
        for _ in range(coach.DAILY_LIMIT):
            AiMessage.objects.create(user=self.maria, role='user', text='?')
        response = self.client.post('/api/ai/messages/', {'text': 'Ещё'})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()['left'], 0)

    def test_plan_changes_go_to_the_coach(self):
        message = self.client.post('/api/ai/messages/', {
            'text': 'Можно поднять калории? Вечером голодная'}).json()[
            'message']
        self.assertTrue(message['handoff'])
        self.assertFalse(message['handed'])
        self.assertFalse(self.maria.ai_memory.exists())
        self.assertEqual(message['offers'][0]['text'],
                         'Вечером часто голоден(на)')
        with mock.patch('tgbot.onboarding.send_later') as send:
            response = self.client.post(
                f'/api/ai/messages/{message["id"]}/handoff/',
                {'text': 'Прошу 1900 ккал'})
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()['handed'])
        handoff = AiHandoff.objects.get()
        self.assertEqual((handoff.coach, handoff.text),
                         (self.coach, 'Прошу 1900 ккал'))
        text, _ = send.call_args[0][1](self.coach)
        self.assertIn('Прошу 1900 ккал', text)
        self.assertEqual(self.client.post(
            f'/api/ai/messages/{message["id"]}/handoff/').status_code, 400)

    def test_no_coach_no_handoff(self):
        CoachClient.objects.all().delete()
        Project.objects.all().delete()
        self.client.force_authenticate(User.objects.get(pk=self.maria.pk))
        message = self.client.post('/api/ai/messages/', {
            'text': 'Можно поднять калории?'}).json()['message']
        self.assertIsNone(message['handoff'])

    def test_feedback(self):
        message = self.client.get('/api/ai/').json()['messages'][0]
        url = f'/api/ai/messages/{message["id"]}/feedback/'
        self.assertEqual(self.client.post(url, {'value': -1},
                                          format='json').json(),
                         {'feedback': -1})
        self.assertEqual(AiMessage.objects.get(pk=message['id']).feedback,
                         -1)

    def test_plan_is_made_once_a_day(self):
        first = self.client.get('/api/ai/plan/').json()
        self.assertIn('Мария', first['greeting'])
        self.assertEqual(len(first['todo']), 3)
        self.assertEqual(first['fixes'][0]['fix'],
                         'Творог 200 г на ужин — +34 г белка.')
        self.assertEqual(
            [x['key'] for x in first['stats']],
            ['calories', 'protein', 'fiber', 'sugar'])
        with mock.patch('aicoach.providers.FakeProvider.complete') as call:
            self.assertEqual(self.client.get('/api/ai/plan/').json(), first)
            call.assert_not_called()
        self.assertEqual(AiPlan.objects.count(), 1)

    def test_rules_follow_the_goal(self):
        from training.models import Project

        Project.objects.filter(user=self.maria).update(goal='gain')
        text = context.build(self.maria, date.today())['text']
        self.assertIn('Правила BFN', text)
        self.assertIn('Цель — набор массы', text)
        self.assertNotIn('Цель — снижение', text)

    def test_fixes_are_cleaned(self):
        from aicoach.coach import clean_fixes

        self.assertEqual(clean_fixes('нет'), [])
        self.assertEqual(clean_fixes(
            [{'title': 'a', 'fix': 'b'}, {'title': 'без замены'}, 'x',
             {'title': 'c', 'fix': 'd'}, {'title': 'e', 'fix': 'f'},
             {'title': 'g', 'fix': 'h'}]),
            [{'title': 'a', 'fix': 'b'}, {'title': 'c', 'fix': 'd'},
             {'title': 'e', 'fix': 'f'}])

    def test_memory_and_switches(self):
        fact = AiMemory.objects.create(user=self.maria, text='Не ест рыбу')
        data = self.client.get('/api/ai/memory/').json()
        self.assertEqual(data['facts'][0]['text'], 'Не ест рыбу')
        self.assertTrue(data['prefs']['use_diary'])
        data = self.client.patch('/api/ai/memory/', {'use_diary': False},
                                 format='json').json()
        self.assertFalse(data['prefs']['use_diary'])
        self.assertNotIn('Дневник',
                         context.build(self.maria, date.today())['text'])
        self.assertEqual(self.client.delete(
            f'/api/ai/memory/{fact.id}/').status_code, 204)
        self.assertFalse(AiMemory.objects.exists())

    def test_health_answers_never_leave(self):
        answers = {
            'goal': 'Снизить вес',
            'health': ['Диабет / инсулинорезистентность'],
            'health_details': 'метформин', 'eating_disorder': 'Нет',
            'full_name': 'Мария', 'contact': '@maria'}
        Questionnaire.objects.create(user=self.maria, version=1,
                                     consent_at=timezone.now(),
                                     answers=answers)
        brief = context.build(self.maria, coach.today_of(self.maria))
        self.assertIn('Снизить вес', brief['text'])
        for secret in ('Диабет', 'метформин', '@maria'):
            self.assertNotIn(secret, brief['text'])
        self.assertTrue(brief['careful'])
        self.assertIn('особенности здоровья', coach.system_for(brief))

    def test_parse_survives_plain_text(self):
        self.assertEqual(coach.parse('Просто текст'),
                         {'text': 'Просто текст'})
        self.assertEqual(coach.parse('Вот: {"text": "ok", "chips": []}')[
            'text'], 'ok')
        chips = ['a', 'a', 'x' * 60, 'b', 'c', 'd']
        self.assertEqual(coach.clean_chips(chips), ['a', 'b', 'c'])


def openai_answer(text='{"text": "Привет", "chips": ["Ок"]}', status=200):
    response = mock.Mock(status_code=status)
    response.json.return_value = {
        'choices': [{'message': {'content': text}}],
        'usage': {'prompt_tokens': 1000, 'completion_tokens': 500},
    } if status == 200 else {'error': {'code': 'rate_limit_exceeded'}}
    return response


@override_settings(AI_PROVIDER='openai', AI_API_KEY='sk-test',
                   AI_MODEL='gpt-5-mini', AI_BETA_USERS='',
                   AI_LIMITS='free:3,program:6,coach:10',
                   AI_MONTHLY_BUDGET_USD=1, AI_PRICE_IN=0.25,
                   AI_PRICE_OUT=2.0)
class OpenAITests(APITestCase):
    def setUp(self):
        cache.clear()
        self.maria = make_user('maria', first='Мария')
        self.client.force_authenticate(self.maria)

    def test_no_key_keeps_black_quiet(self):
        with override_settings(AI_API_KEY=''):
            with self.assertRaises(ProviderError):
                coach.providers.get()

    @mock.patch('aicoach.providers.requests.post')
    def test_answers_and_counts_the_spend(self, post):
        post.return_value = openai_answer()
        response = self.client.post('/api/ai/messages/', {'text': 'Привет'})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['message']['text'], 'Привет')
        body = post.call_args.kwargs['json']
        self.assertEqual(body['model'], 'gpt-5-mini')
        self.assertEqual(body['response_format'], {'type': 'json_object'})
        self.assertEqual(body['messages'][0]['role'], 'system')
        self.assertNotIn('maria@example.com', str(body))
        usage = AiUsage.objects.get(kind='reply')
        self.assertEqual((usage.tokens_in, usage.tokens_out), (1000, 500))
        self.assertAlmostEqual(float(usage.cost_usd), 0.00125)

    @mock.patch('aicoach.providers.requests.post')
    def test_failed_call_is_not_counted(self, post):
        post.return_value = openai_answer(status=429)
        response = self.client.post('/api/ai/messages/', {'text': 'Привет'})
        self.assertEqual(response.status_code, 503)
        self.assertFalse(AiMessage.objects.filter(role='user').exists())
        self.assertEqual(coach.left_today(self.maria), 3)

    @mock.patch('aicoach.providers.requests.post')
    def test_month_budget_stops_calls(self, post):
        AiUsage.objects.create(user=self.maria, kind='reply', cost_usd=1)
        response = self.client.post('/api/ai/messages/', {'text': 'Привет'})
        self.assertEqual(response.status_code, 503)
        post.assert_not_called()

    @mock.patch('aicoach.providers.requests.post')
    def test_limits_by_tariff(self, post):
        post.return_value = openai_answer()
        self.assertEqual(coach.tariff_of(self.maria), 'free')
        data = self.client.get('/api/ai/')
        self.assertEqual(coach.limit_for(self.maria), 3)
        coach_user = make_user('anna_coach', User.Roles.COACH, 'Анна')
        CoachClient.objects.create(coach=coach_user, client=self.maria)
        maria = User.objects.get(pk=self.maria.pk)
        self.assertEqual(coach.tariff_of(maria), 'coach')
        self.assertEqual(coach.limit_for(maria), 10)
        self.assertIsNotNone(data)

    def test_paid_program_tariff(self):
        from programs.models import (ProgramEnrollment, ProgramPrice,
                                     TrainingProgram)

        program = TrainingProgram.objects.create(title='Сила')
        ProgramPrice.objects.create(program=program, rubles=990)
        enrollment = ProgramEnrollment.objects.create(
            user=self.maria, program=program,
            started_on=coach.today_of(self.maria))
        self.assertEqual(coach.tariff_of(self.maria), 'free')
        enrollment.paid_until = coach.today_of(self.maria) + timedelta(days=9)
        enrollment.save()
        self.assertEqual(coach.tariff_of(self.maria), 'program')
        self.assertEqual(coach.limit_for(self.maria), 6)


class ProviderTests(APITestCase):
    @override_settings(AI_API_KEY='sk-test', AI_MODEL='gpt-5-mini',
                       AI_BASE_URL='https://gw.example.com/v1/',
                       AI_REASONING='low', AI_MAX_TOKENS=900)
    @mock.patch('aicoach.providers.requests.post')
    def test_gateway_and_reasoning(self, post):
        post.return_value = openai_answer('{"text": "ok"}')
        provider = OpenAIProvider()
        self.assertEqual(provider.complete('JSON', []), '{"text": "ok"}')
        self.assertEqual(post.call_args.args[0],
                         'https://gw.example.com/v1/chat/completions')
        self.assertEqual(post.call_args.kwargs['json']['reasoning_effort'],
                         'low')
        self.assertEqual(provider.usage, (1000, 500))


class ReasoningTests(APITestCase):
    @override_settings(AI_API_KEY='sk-test', AI_REASONING='none')
    @mock.patch('aicoach.providers.requests.post')
    def test_none_is_not_sent(self, post):
        post.return_value = openai_answer('{"text": "ok"}')
        OpenAIProvider().complete('JSON', [])
        self.assertNotIn('reasoning_effort', post.call_args.kwargs['json'])


class ProviderErrorTests(APITestCase):
    @override_settings(AI_API_KEY='sk-test', AI_REASONING='minimal')
    @mock.patch('aicoach.providers.requests.post')
    def test_retries_without_reasoning(self, post):
        refused = mock.Mock(status_code=400)
        refused.json.return_value = {'error': {
            'code': 'unsupported_value', 'param': 'reasoning_effort'}}
        post.side_effect = [refused, openai_answer('{"text": "ok"}')]
        self.assertEqual(OpenAIProvider().complete('JSON', []),
                         '{"text": "ok"}')
        self.assertNotIn('reasoning_effort',
                         post.call_args_list[1].kwargs['json'])

    @override_settings(AI_API_KEY='sk-test')
    @mock.patch('aicoach.providers.requests.post')
    def test_reason_is_logged_for_admins(self, post):
        refused = mock.Mock(status_code=429)
        refused.json.return_value = {'error': {
            'code': 'insufficient_quota', 'type': 'insufficient_quota'}}
        post.return_value = refused
        with self.assertLogs('aicoach.providers', 'ERROR') as logs:
            with self.assertRaises(ProviderError):
                OpenAIProvider().complete('JSON', [])
        self.assertIn('insufficient_quota', logs.output[0])
        self.assertIn('Billing', logs.output[0])


@override_settings(AI_PROVIDER='fake', AI_BETA_USERS='')
class TrainingTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.maria = make_user('maria', first='Мария')

    def test_no_workouts_by_default(self):
        brief = context.build(self.maria, coach.today_of(self.maria))
        system = coach.system_for(brief)
        self.assertIn('Тренировки не', system)
        self.assertIn('"workout": null', coach.system_for(brief, coach.PLAN))
        with mock.patch('aicoach.context.workout_lines') as lines:
            context.build(self.maria, coach.today_of(self.maria))
            lines.assert_not_called()

    def test_own_workout_facts(self):
        from programs.models import OwnWorkout
        today = coach.today_of(self.maria)
        for done in (True, False):
            OwnWorkout.objects.create(
                user=self.maria, done_on=today, done=done,
                minutes=45, effort=7, note='private')
        lines = context.workout_lines(self.maria, today)
        self.assertEqual(len(lines), 1)
        self.assertIn('RPE: 7', lines[0])
        self.assertNotIn('private', lines[0])

    @override_settings(AI_TRAINING=True)
    def test_workouts_when_on(self):
        brief = context.build(self.maria, coach.today_of(self.maria))
        self.assertNotIn('Тренировки не', coach.system_for(brief))


@override_settings(AI_PROVIDER='fake')
class ProgramFormatTests(APITestCase):
    def setUp(self):
        from programs.models import ProgramAuthor, TrainingProgram

        cache.clear()
        self.program = TrainingProgram.objects.create(title='Сила',
                                                      slug='sila')
        self.coach = make_user('anna_coach', User.Roles.COACH, 'Анна')
        ProgramAuthor.objects.create(program=self.program, user=self.coach)
        self.url = '/api/admin/programs/sila/import/format/'

    def test_numbered_timer_from_single_section_provider(self):
        from .tests_timed import SOURCE

        self.client.force_authenticate(self.coach)
        response = self.client.post('/api/coach/personal/first-week/format/', {
            'start': '2026-12-21',
            'text': '23.12.2026 · Тренировка\n' + SOURCE,
        })
        self.assertEqual(response.status_code, 200)
        text = response.json()['text']
        self.assertEqual(text.count('## '), 3)
        self.assertLess(text.index('60 кг'), text.index('6 рывков'))
        self.assertIn('08:00–10:00', text)

    def test_first_week_preview_does_not_assign(self):
        from programs.models import TrainingProgram

        before = TrainingProgram.objects.count()
        url = '/api/coach/personal/first-week/format/'
        data = {'start': '2026-12-21', 'text': 'Присед 5х5'}
        self.assertIn(self.client.post(url, data).status_code, (401, 403))
        self.client.force_authenticate(self.coach)
        self.assertEqual(self.client.post(url, {}).status_code, 400)
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 200)
        self.assertIn('Присед', response.json()['text'])
        self.assertEqual(TrainingProgram.objects.count(), before)

    def test_coach_of_the_program_gets_the_template(self):
        self.client.force_authenticate(self.coach)
        self.assertTrue(self.client.get('/api/users/me/').json()['ai_tools'])
        response = self.client.post(self.url, {
            'text': 'Присед 5х5\n- Жим лёжа 3х8'})
        self.assertEqual(response.status_code, 200)
        text = response.json()['text']
        self.assertTrue(text.startswith('# День 1'))
        self.assertIn('• Присед 5х5', text)
        self.assertIn('• Жим лёжа 3х8', text)

    def test_only_its_staff(self):
        other = make_user('boris_coach', User.Roles.COACH)
        self.client.force_authenticate(other)
        self.assertEqual(self.client.post(self.url, {'text': 'x'})
                         .status_code, 403)
        self.client.force_authenticate(make_user('maria'))
        self.assertEqual(self.client.post(self.url, {'text': 'x'})
                         .status_code, 403)

    def test_empty_long_and_off(self):
        self.client.force_authenticate(self.coach)
        self.assertEqual(self.client.post(self.url, {'text': ' '})
                         .status_code, 400)
        self.assertEqual(self.client.post(self.url, {'text': 'x' * 7000})
                         .status_code, 400)
        with override_settings(AI_PROVIDER=''):
            self.assertEqual(self.client.post(self.url, {'text': 'x'})
                             .status_code, 404)

    def test_template_by_program_mode(self):
        from aicoach import programs
        from programs.models import ProgramSchedule

        self.assertIn('# День N', programs.system_for(self.program))
        ProgramSchedule.objects.create(program=self.program,
                                       starts_on=date(2026, 12, 1))
        self.program.refresh_from_db()
        system = programs.system_for(self.program)
        self.assertIn('01.12.2026', system)
        self.assertIn('ШАБЛОН ПРОГРАММЫ BLACK FOX', system)

    @override_settings(AI_PROVIDER='openai', AI_API_KEY='sk-test')
    @mock.patch('aicoach.providers.requests.post')
    def test_daily_limit_and_spend(self, post):
        from aicoach import programs

        post.return_value = openai_answer('{"text": "# День 1 · Сила"}')
        self.client.force_authenticate(self.coach)
        response = self.client.post(self.url, {'text': 'Присед'})
        self.assertEqual(response.json()['text'], '# День 1 · Сила')
        self.assertEqual(post.call_args.kwargs['json'][
            'max_completion_tokens'], programs.MAX_TOKENS)
        self.assertEqual(AiUsage.objects.get().kind, 'program')
        with mock.patch.object(programs, 'DAILY', 1):
            self.assertEqual(self.client.post(self.url, {'text': 'x'})
                             .status_code, 429)


class DynamicsModelTests(APITestCase):
    """The same cases as the app's weightModel.test.ts: Фокс and the
    «Динамика» screen must name the same numbers."""

    TODAY = date(2026, 11, 26)

    def back(self, n):
        return self.TODAY - timedelta(days=n)

    def test_one_outlier_does_not_tilt_the_pace(self):
        points = [(self.back(6 - i), 80 - i * 0.05) for i in range(7)]
        points[3] = (points[3][0], 77)
        self.assertAlmostEqual(dynamics.robust_slope(points), -0.05, 2)

    def test_three_weigh_ins_do_not_dive(self):
        model = dynamics.build_model(
            {self.back(8): 85, self.back(4): 83.2, self.back(0): 82.5},
            self.TODAY)
        self.assertEqual(model['basis'], 'scale')
        self.assertLessEqual(abs(model['rate'] * 7),
                             model['current'] * 0.01 + 1e-9)
        y, low, high = dynamics.project(model, 30)
        self.assertGreater(y, model['current'] - 4)
        self.assertLess(low, y)
        self.assertGreater(high, y)

    def test_leans_on_energy_while_weigh_ins_are_few(self):
        model = dynamics.build_model(
            {self.back(10): 85, self.back(5): 83, self.back(0): 82.6},
            self.TODAY, {'per_day': -500, 'days': 14})
        self.assertEqual(model['basis'], 'both')
        self.assertLess(model['scale_share'], 0.5)
        self.assertTrue(-0.15 < model['rate'] < -0.05)

    def test_pace_fades_and_stops_at_the_target(self):
        model = dynamics.build_model(
            {self.back(27 - i): 80 - i * 0.07 for i in range(28)},
            self.TODAY, target=77)
        in30 = model['current'] - dynamics.project(model, 30)[0]
        later = (dynamics.project(model, 60)[0]
                 - dynamics.project(model, 90)[0])
        self.assertLess(later, in30)
        self.assertGreaterEqual(dynamics.project(model, 365)[0], 77)

    def test_goal_date_or_why_not(self):
        weights = {self.back(20 - i): 80 - i * 0.05 for i in range(21)}
        eta = dynamics.goal_eta(
            dynamics.build_model(weights, self.TODAY, target=76), self.TODAY)
        self.assertEqual(eta['status'], 'ok')
        up = dynamics.goal_eta(
            dynamics.build_model(weights, self.TODAY, target=85), self.TODAY)
        self.assertEqual(up['status'], 'stalled')
        self.assertEqual(dynamics.goal_eta(dynamics.build_model(
            {self.TODAY: 80}, self.TODAY, target=75), self.TODAY)['status'],
            'insufficient')


@override_settings(AI_PROVIDER='fake', AI_BETA_USERS='', AI_LIMITS='')
class DynamicsBriefTests(APITestCase):
    def setUp(self):
        from activity.models import ActivityDay

        cache.clear()
        self.maria = make_user('maria', first='Мария')
        self.today = coach.today_of(self.maria)
        start = self.today - timedelta(days=27)
        Project.objects.create(
            user=self.maria,
            coach=make_user('anna_coach', User.Roles.COACH, 'Анна'),
            start_date=start, start_weight=80,
            target_weight=74, target_calories=1800, target_carbohydrate=190,
            target_fat=60, target_fiber=25, target_protein=120,
            target_sugar=50)
        for n in range(28):
            day = start + timedelta(days=n)
            FoodDiary.objects.create(
                user=self.maria, date=day, calories_actual=1800,
                calories_target=1800, protein_actual=110,
                protein_target=120, weight_actual=round(80 - n * 0.06, 2))
            ActivityDay.objects.create(user=self.maria, date=day,
                                       calories_burned=2300)
        self.client.force_authenticate(self.maria)

    def test_brief_carries_trend_balance_and_weeks(self):
        text = context.build(self.maria, self.today)['text']
        self.assertIn('Вес по тренду сейчас', text)
        self.assertIn('Прогноз, если так и дальше', text)
        self.assertIn('Цель 74,0 кг', text)
        self.assertIn('эта неделя:', text)
        self.assertIn('с начала проекта: −14 000 ккал за 28 дн.', text)
        self.assertIn('По неделям', text)
        self.assertIn('(текущая, по сегодня)', text)
        # −14 000 kcal ≈ −1,8 kg by the estimate, the scale lost ~1,4.
        self.assertIn('С начала проекта по расчёту −1,8 кг', text)

    def test_numbers_match_the_screen_math(self):
        a = dynamics.analyse(self.maria, self.today)
        project_total = dict(a['periods'])['с начала проекта']
        self.assertEqual(project_total['days'], 28)
        self.assertEqual(project_total['balance'], -14000)
        self.assertEqual(a['model']['basis'], 'both')
        self.assertAlmostEqual(a['model']['rate'] * 7, -0.42, 1)

    def test_diary_switch_hides_the_dynamics(self):
        prefs = context.prefs_of(self.maria)
        prefs.use_diary = False
        prefs.save()
        self.assertNotIn('Вес по тренду', context.build(
            self.maria, self.today)['text'])

    def test_a_broken_dynamics_does_not_cost_the_answer(self):
        with mock.patch('aicoach.dynamics.lines', side_effect=ValueError):
            text = context.build(self.maria, self.today)['text']
        self.assertIn('Дневник', text)
        self.assertNotIn('Вес по тренду', text)

    def test_dynamics_review_on_request(self):
        with mock.patch.object(coach, 'complete',
                               wraps=coach.complete) as call:
            reply = self.client.post('/api/ai/messages/',
                                     {'text': coach.DYNAMICS_ASK},
                                     format='json').json()['message']
        self.assertIn('разбор динамики', call.call_args.args[2])
        self.assertIn('**в графике**', reply['text'])
        self.assertIn('кг в неделю', reply['text'])

    def test_monday_opener_is_the_week_review(self):
        monday = self.today - timedelta(days=self.today.weekday())
        with mock.patch.object(coach, 'today_of', return_value=monday):
            with mock.patch.object(coach, 'complete',
                                   wraps=coach.complete) as call:
                coach.ensure_opener(self.maria)
        self.assertIn('Разбор\nнедели', call.call_args.args[2])

    def test_no_week_review_when_careful(self):
        Questionnaire.objects.create(
            user=self.maria, version=1, consent_at=timezone.now(),
            answers={'eating_disorder': 'Да'})
        monday = self.today - timedelta(days=self.today.weekday())
        with mock.patch.object(coach, 'today_of', return_value=monday):
            with mock.patch.object(coach, 'complete',
                                   wraps=coach.complete) as call:
                coach.ensure_opener(self.maria)
        self.assertNotIn('Разбор\nнедели', call.call_args.args[2])


@override_settings(AI_PROVIDER='fake', AI_BETA_USERS='', AI_LIMITS='')
class ContinuityTests(APITestCase):
    """Фокс keeps the thread: the summary, agreements, memory by kind,
    his own day plans, the coach's words and the questions sent."""

    def setUp(self):
        cache.clear()
        self.coach = make_user('anna_coach', User.Roles.COACH, 'Анна')
        self.maria = make_user('maria', first='Мария')
        CoachClient.objects.create(coach=self.coach, client=self.maria)
        self.today = coach.today_of(self.maria)
        self.client.force_authenticate(self.maria)

    def talk(self, pairs):
        for n in range(pairs):
            AiMessage.objects.create(user=self.maria, role='user',
                                     text=f'вопрос {n}')
            AiMessage.objects.create(user=self.maria, role='coach',
                                     text=f'ответ {n}')

    def brief(self):
        return context.build(self.maria, self.today)['text']

    def test_long_talk_is_folded_into_the_summary(self):
        self.talk(15)  # 30 lines: still whole
        self.assertFalse(coach.summarize(self.maria))
        with mock.patch.object(coach, 'DAILY_LIMIT', 100):
            self.client.post('/api/ai/messages/', {'text': 'Привет'},
                             format='json')
        summary = AiSummary.objects.get(user=self.maria)
        self.assertIn('вопрос 0', summary.text)
        self.assertIn('вопрос 9', summary.text)
        self.assertNotIn('вопрос 10', summary.text)
        history = coach.history(self.maria)
        self.assertEqual(history[0]['content'], 'вопрос 10')
        self.assertEqual(len(history), 12)
        self.assertIn('Коротко о прошлых разговорах', self.brief())

    def test_summary_failure_keeps_the_answer(self):
        self.talk(15)
        real = coach.complete

        def flaky(user, kind, *args, **kwargs):
            if kind == AiUsage.Kind.SUMMARY:
                raise ProviderError('down')
            return real(user, kind, *args, **kwargs)

        with mock.patch.object(coach, 'DAILY_LIMIT', 100):
            with mock.patch.object(coach, 'complete', flaky):
                response = self.client.post(
                    '/api/ai/messages/', {'text': 'Привет'}, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(coach.summary_of(self.maria).upto, 0)
        self.assertEqual(len(coach.history(self.maria)), coach.HISTORY)

    def test_agreement_starts_on_clients_local_date(self):
        from datetime import datetime, timezone as tz

        item = AiMemory.objects.create(
            user=self.maria, kind='agreement', text='Завтрак',
            until=date(2026, 12, 28))
        AiMemory.objects.filter(pk=item.pk).update(
            created_at=datetime(2026, 12, 21, 22, 30, tzinfo=tz.utc))
        lines = context.agreement_lines(self.maria, date(2026, 12, 22))
        self.assertIn('с 22.12 до 28.12', '\n'.join(lines))

    def test_agreement_and_memory_kinds(self):
        response = self.client.post(
            '/api/ai/messages/',
            {'text': 'Да, попробую творог'}, format='json')
        proposal = response.data['message']['agreement']
        self.assertFalse(self.maria.ai_memory.filter(
            kind='agreement').exists())
        self.client.post('/api/ai/agreements/',
                         dict(proposal, action='create'), format='json')
        agreement = AiMemory.objects.get(user=self.maria, kind='agreement')
        self.assertEqual(agreement.until, self.today + timedelta(days=6))
        offer = response.data['message']['offers'][0]
        self.client.post('/api/ai/memory/', dict(offer, from_chat=True),
                         format='json')
        fact = AiMemory.objects.get(user=self.maria, kind='routine')
        self.assertEqual(fact.text, 'Завтракает в 8 утра')
        brief = self.brief()
        self.assertIn('Режим и тренировки: Завтракает в 8 утра.', brief)
        self.assertIn(f'- идёт, с {self.today:%d.%m} до '
                      f'{agreement.until:%d.%m}: Творог на завтрак', brief)
        # Said again: no second agreement.
        self.client.post('/api/ai/messages/', {'text': 'договорились'},
                         format='json')
        self.assertEqual(AiMemory.objects.filter(
            user=self.maria, kind='agreement').count(), 1)
        data = self.client.get('/api/ai/memory/').json()
        self.assertEqual([f['kind'] for f in data['facts']], ['routine'])
        self.assertTrue(data['agreements'][0]['running'])

    def test_finished_agreement_asks_how_it_went(self):
        old = AiMemory.objects.create(
            user=self.maria, kind='agreement', text='Вода 2 литра',
            until=self.today - timedelta(days=2))
        self.assertIn(f'- закончилась {old.until:%d.%m}', self.brief())
        self.assertIn('спроси, как получилось', self.brief())
        old.until = self.today - timedelta(days=8)
        old.save()
        self.assertNotIn('Вода 2 литра', self.brief())
        self.assertEqual(len(self.client.get(
            '/api/ai/memory/').json()['agreements']), 1)

    def test_agreements_are_capped(self):
        for n in range(4):
            res = self.client.post('/api/ai/agreements/', dict(
                action='create', text=f'шаг {n}', metric='manual', days=28),
                format='json')
            self.assertEqual(res.status_code, 200 if n < 3 else 400)
        running = self.maria.ai_memory.filter(kind='agreement')
        self.assertEqual(running.count(), 3)
        self.assertEqual(running.get(text='шаг 0').until,
                         self.today + timedelta(days=27))

    def test_memory_full_of_questionnaire_facts(self):
        for n in range(coach.MEMORY_LIMIT):
            AiMemory.objects.create(user=self.maria, text=f'анкета {n}',
                                    source='questionnaire')
        self.assertEqual(self.client.post('/api/ai/memory/', {
            'text': 'новое', 'kind': 'food'}).status_code, 409)
        self.assertEqual(self.maria.ai_memory.count(), coach.MEMORY_LIMIT)

    def test_plans_handoffs_and_coach_words(self):
        AiPlan.objects.create(
            user=self.maria, date=self.today - timedelta(days=1),
            data={'todo': ['Белок на завтрак', 'Шаги 8000']})
        AiHandoff.objects.create(user=self.maria, coach=self.coach,
                                 text='Можно поднять калории?')
        DayComment.objects.create(client=self.maria, coach=self.coach,
                                  date=self.today - timedelta(days=1),
                                  text='Отличный день, так держать')
        brief = self.brief()
        self.assertIn('Вчера ты предложил в «Плане на день»: Белок на '
                      'завтрак; Шаги 8000.', brief)
        self.assertIn('«Можно поднять калории?» — тренер ещё не открыл',
                      brief)
        self.assertIn('«Отличный день, так держать»', brief)
        context.prefs_of(self.maria).__class__.objects.filter(
            user=self.maria).update(use_diary=False)
        self.assertNotIn('Отличный день', self.brief())

    def test_forget_the_summary(self):
        AiSummary.objects.create(user=self.maria, text='- было', upto=7)
        self.assertEqual(self.client.get(
            '/api/ai/memory/').json()['summary'], '- было')
        self.assertEqual(self.client.delete(
            '/api/ai/memory/summary/').status_code, 204)
        summary = AiSummary.objects.get(user=self.maria)
        self.assertEqual((summary.text, summary.upto), ('', 7))
        self.assertNotIn('Коротко о прошлых', self.brief())
