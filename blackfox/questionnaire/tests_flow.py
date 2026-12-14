from datetime import date, timedelta
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from coaching.models import CoachClient
from questionnaire import flow
from questionnaire.models import ApplicationProgress, Questionnaire
from questionnaire.notifications import applicant_reply
from questionnaire.tests import ANSWERS, URL, QuestionnaireTestCase
from tgbot.tests import BOT_TOKEN, TG_ID, make_init_data
from training.models import Project

Stage = ApplicationProgress.Stage


def make_application(user=None, days_ago=0, **extra):
    application = Questionnaire.objects.create(
        version=2, answers=ANSWERS, consent_at=timezone.now(), user=user,
        **extra,
    )
    if days_ago:
        Questionnaire.objects.filter(pk=application.pk).update(
            created_at=timezone.now() - timedelta(days=days_ago))
        application.refresh_from_db()
    return application


def make_project(user, coach):
    return Project.objects.create(
        user=user, coach=coach, start_date=date.today(), start_weight=84,
        target_weight=75, target_calories=2000, target_carbohydrate=200,
        target_fat=70, target_fiber=25, target_protein=140, target_sugar=50,
    )


@mock.patch('questionnaire.flow.notify_coach_of_application')
class StageTests(QuestionnaireTestCase):

    def setUp(self):
        super().setUp()
        self.client.force_authenticate(self.admin)

    def patch(self, application, **data):
        return self.client.patch(f'{URL}{application.pk}/', data,
                                 format='json')

    def test_new_by_default_and_contacted_with_a_note(self, _):
        application = make_application()
        row = self.client.get(f'{URL}{application.pk}/').json()
        self.assertEqual(row['stage'], 'new')
        response = self.patch(application, stage='contacted',
                              note='Созвонились, ждёт тренера')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['stage'], 'contacted')
        self.assertEqual(response.json()['note'], 'Созвонились, ждёт тренера')
        self.assertIsNotNone(application.progress.first_response_at)

    def test_decline_needs_a_reason(self, _):
        application = make_application()
        self.assertEqual(self.patch(application, stage='declined')
                         .status_code, 400)
        response = self.patch(application, stage='no_answer',
                              reason='Не отвечает 3 дня')
        self.assertEqual(response.json()['reason'], 'Не отвечает 3 дня')
        application.refresh_from_db()
        self.assertEqual(application.status, 'declined')  # old field in step

    def test_assigned_and_active_are_not_set_by_hand(self, _):
        application = make_application()
        self.assertEqual(self.patch(application, stage='active').status_code,
                         400)

    def test_archive_after_30_days(self, _):
        old = make_application()
        flow.set_stage(old, Stage.DECLINED, reason='Дорого',
                       now=timezone.now() - timedelta(days=31))
        fresh = make_application()
        ids = [r['id'] for r in self.client.get(URL).json()]
        self.assertEqual(ids, [fresh.pk])
        archived = self.client.get(URL, {'archived': 1}).json()
        self.assertEqual([r['id'] for r in archived], [old.pk])
        self.assertTrue(archived[0]['archived'])

    def test_assign_coach_of_a_linked_client(self, notify):
        application = make_application(user=self.client_user)
        response = self.client.post(f'{URL}{application.pk}/assign/',
                                    {'coach': 'coach'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['stage'], 'assigned')
        self.assertEqual(response.json()['coach']['username'], 'coach')
        link = CoachClient.objects.get(client=self.client_user)
        self.assertEqual(link.coach, self.coach)
        notify.assert_called_once()

    def test_assign_refused_when_another_coach_has_the_plan(self, _):
        other = self.make_coach('wolf')
        make_project(self.client_user, other)
        application = make_application(user=self.client_user)
        response = self.client.post(f'{URL}{application.pk}/assign/',
                                    {'coach': 'coach'}, format='json')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.client.post(
            f'{URL}{application.pk}/assign/', {'coach': 'client'},
            format='json').status_code, 400)

    def test_plan_makes_it_active(self, _):
        application = make_application(user=self.client_user)
        flow.assign_coach(application, self.coach)
        make_project(self.client_user, self.coach)
        application.refresh_from_db()
        self.assertEqual(flow.stage_of(application), Stage.ACTIVE)
        self.assertIsNotNone(application.progress.active_at)
        self.assertEqual(application.status, 'accepted')

    def test_plan_made_before_the_stages_counts_as_active(self, _):
        application = make_application(user=self.client_user)
        make_project(self.client_user, self.coach)
        ApplicationProgress.objects.all().delete()  # as before this table
        row = self.client.get(f'{URL}{application.pk}/').json()
        self.assertEqual(row['stage'], 'active')
        self.assertEqual(row['project']['coach']['username'], 'coach')
        self.assertEqual(self.client.get(URL).json()[0]['stage'], 'active')

    def test_no_project_field_without_a_plan(self, _):
        application = make_application(user=self.client_user)
        row = self.client.get(f'{URL}{application.pk}/').json()
        self.assertIsNone(row['project'])
        self.assertEqual(row['stage'], 'new')

    def test_sign_up_later_goes_to_the_assigned_coach(self, _):
        application = make_application()
        flow.assign_coach(application, self.coach)
        token = self.client.post(f'{URL}{application.pk}/invite/').json()[
            'url'].split('claim=')[1]
        self.client.force_authenticate(self.client_user)
        response = self.client.post(f'{URL}claim/', {'claim_token': token},
                                    format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(CoachClient.objects.get(client=self.client_user)
                         .coach, self.coach)

    def test_only_admin(self, _):
        application = make_application()
        self.client.force_authenticate(self.coach)
        self.assertEqual(self.client.post(f'{URL}{application.pk}/assign/',
                                          {'coach': 'coach'}, format='json')
                         .status_code, 403)
        self.assertEqual(self.client.get(f'{URL}funnel/').status_code, 403)

    def make_coach(self, name):
        from questionnaire.tests import make_user
        return make_user(name, self.coach.Roles.COACH)


@mock.patch('questionnaire.flow.notify_coach_of_application')
class CoachApplicationsTests(QuestionnaireTestCase):

    def test_coach_sees_only_assigned_unlinked_ones(self, _):
        mine = make_application()
        flow.assign_coach(mine, self.coach)
        make_application()  # not assigned
        linked = make_application(user=self.client_user)
        flow.assign_coach(linked, self.coach)  # in «Мои клиенты» instead
        self.client.force_authenticate(self.coach)
        rows = self.client.get('/api/coach/applications/').json()
        self.assertEqual([r['id'] for r in rows], [mine.pk])
        self.assertEqual(rows[0]['contact'], '@ivan')
        self.assertNotIn('answers', rows[0])
        detail = self.client.get(f'/api/coach/applications/{mine.pk}/')
        self.assertEqual(detail.json()['answers']['diagnoses'], 'Гастрит')
        invite = self.client.post(
            f'/api/coach/applications/{mine.pk}/invite/')
        self.assertIn('claim=', invite.json()['url'])

    def test_other_coach_cannot_open_it(self, _):
        from questionnaire.tests import make_user
        wolf = make_user('wolf', self.coach.Roles.COACH)
        application = make_application()
        flow.assign_coach(application, self.coach)
        self.client.force_authenticate(wolf)
        self.assertEqual(self.client.get(
            f'/api/coach/applications/{application.pk}/').status_code, 404)


@override_settings(TELEGRAM_NOTIFY_CHAT_ID='-100',
                   TELEGRAM_BOT_TOKEN=BOT_TOKEN,
                   APP_BASE_URL='https://app.example.test')
class ReminderTests(QuestionnaireTestCase):

    @mock.patch('tgbot.telegram_api.send_message', return_value='sent')
    def test_client_with_a_plan_is_not_nagged_about(self, send):
        planned = make_application(user=self.client_user, days_ago=2)
        Project.objects.create(
            user=self.client_user, coach=self.coach,
            start_date=date.today(), start_weight=84, target_weight=75,
            target_calories=2000, target_carbohydrate=200, target_fat=70,
            target_fiber=25, target_protein=140, target_sugar=50)
        ApplicationProgress.objects.filter(questionnaire=planned).delete()
        self.assertEqual(flow.remind_admin(), 0)
        send.assert_not_called()

    @mock.patch('tgbot.telegram_api.send_message', return_value='sent')
    def test_admin_reminded_once_about_day_old_new_ones(self, send):
        stale = make_application(days_ago=2)
        make_application()  # fresh
        make_application(days_ago=30)  # too old to nag about
        handled = make_application(days_ago=2)
        flow.set_stage(handled, Stage.CONTACTED)
        self.assertEqual(flow.remind_admin(), 1)
        text = send.call_args[0][1]
        self.assertIn(f'№{stale.pk}', text)
        self.assertNotIn('Гастрит', text)  # never health data
        self.assertEqual(flow.remind_admin(), 0)


@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN)
class AutoreplyTests(QuestionnaireTestCase):

    @mock.patch('questionnaire.serializers.reply_to_applicant')
    @mock.patch('questionnaire.serializers.notify_new_questionnaire')
    def test_mini_app_sender_gets_an_answer(self, _, reply):
        plan = {'calories': 1750, 'protein': 126, 'fat': 70, 'carbs': 160}
        with self.captureOnCommitCallbacks(execute=True):
            response = self.submit(tg_init_data=make_init_data(), plan=plan)
        self.assertEqual(response.status_code, 201, response.content)
        application = Questionnaire.objects.get()
        self.assertEqual(application.progress.telegram_id, TG_ID)
        reply.assert_called_once()
        self.assertEqual(reply.call_args[0][1], TG_ID)

    @mock.patch('questionnaire.serializers.reply_to_applicant')
    def test_forged_init_data_is_ignored(self, reply):
        response = self.submit(tg_init_data='user=%7B%22id%22%3A1%7D&hash=x')
        self.assertEqual(response.status_code, 201)
        self.assertFalse(ApplicationProgress.objects.exists())
        reply.assert_not_called()

    def test_reply_text(self):
        application = make_application()
        text = applicant_reply(application, {'calories': 1750, 'protein': 126,
                                             'fat': 70, 'carbs': 160})
        self.assertIn('Тренер напишет вам до', text)
        self.assertIn('1750 ккал', text)
        self.assertNotIn('Гастрит', text)


@mock.patch('questionnaire.flow.notify_coach_of_application')
class FunnelTests(QuestionnaireTestCase):

    def test_weekly_counts(self, _):
        a = make_application(user=self.client_user)
        flow.set_stage(a, Stage.CONTACTED,
                       now=a.created_at + timedelta(hours=3))
        flow.assign_coach(a, self.coach)
        make_project(self.client_user, self.coach)
        make_application()
        self.client.force_authenticate(self.admin)
        week = self.client.get(f'{URL}funnel/', {'weeks': 2}).json()[-1]
        self.assertEqual((week['received'], week['contacted'],
                          week['assigned'], week['active']), (2, 1, 1, 1))
        self.assertEqual(week['median_response_hours'], 3.0)
        self.assertIsNone(week['paid'])


@mock.patch('questionnaire.flow.notify_coach_of_application')
class CameByLinkTests(QuestionnaireTestCase):
    """A client who came by a coach's link: the application is that
    coach's, not a «Новая» for the admin; moving them takes a yes."""

    def setUp(self):
        super().setUp()
        self.client.force_authenticate(self.admin)

    def make_coach(self, name):
        from questionnaire.tests import make_user
        return make_user(name, self.coach.Roles.COACH)

    def test_joining_marks_the_application_assigned(self, _):
        from coaching.services import join_coach

        application = make_application(user=self.client_user)
        join_coach(self.client_user, self.coach)
        application.refresh_from_db()
        self.assertEqual(flow.stage_of(application), Stage.ASSIGNED)
        self.assertEqual(application.progress.coach, self.coach)
        # Not nagged about and counted as assigned.
        Questionnaire.objects.filter(pk=application.pk).update(
            created_at=timezone.now() - timedelta(days=2))
        self.assertEqual(flow.stale_new(), [])
        self.assertEqual(sum(w['assigned'] for w in flow.funnel(2)), 1)

    def test_application_sent_after_joining(self, _):
        from coaching.services import join_coach

        join_coach(self.client_user, self.coach)
        token = self.submit().json()['claim_token']
        self.client.force_authenticate(self.client_user)
        self.client.post(f'{URL}claim/', {'claim_token': token},
                         format='json')
        application = Questionnaire.objects.get(user=self.client_user)
        self.assertEqual(flow.stage_of(application), Stage.ASSIGNED)
        self.assertEqual(application.progress.coach, self.coach)

    def test_a_plan_makes_it_active(self, _):
        from coaching.services import join_coach

        make_project(self.client_user, self.coach)
        application = make_application(user=self.client_user)
        join_coach(self.client_user, self.coach)
        self.assertEqual(flow.stage_of(application), Stage.ACTIVE)

    def test_no_silent_move_to_another_coach(self, _):
        from coaching.services import join_coach

        other = self.make_coach('wolf')
        application = make_application(user=self.client_user)
        join_coach(self.client_user, self.coach)
        url = f'{URL}{application.pk}/assign/'
        refused = self.client.post(url, {'coach': 'wolf'}, format='json')
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(refused.json()['has_coach']['username'], 'coach')
        self.assertEqual(CoachClient.objects.get(
            client=self.client_user).coach, self.coach)
        moved = self.client.post(url, {'coach': 'wolf', 'force': True},
                                 format='json')
        self.assertEqual(moved.status_code, 200, moved.content)
        self.assertEqual(CoachClient.objects.get(
            client=self.client_user).coach, other)


class CoachAccountTests(QuestionnaireTestCase):
    """A coach who filled the client's application: kept, in the archive
    with a mark, out of the counts and the reminders."""

    def test_in_the_archive_and_out_of_the_counts(self):
        mine = make_application(user=self.coach, days_ago=2)
        real = make_application(user=self.client_user, days_ago=2)
        self.client.force_authenticate(self.admin)
        listed = [r['id'] for r in self.client.get(URL).json()]
        archived = self.client.get(URL, {'archived': 1}).json()
        self.assertEqual(listed, [real.pk])
        self.assertEqual([r['id'] for r in archived], [mine.pk])
        self.assertTrue(archived[0]['coach_account'])
        self.assertTrue(archived[0]['archived'])
        self.assertEqual([q.pk for q in flow.stale_new()], [real.pk])
        self.assertEqual(sum(w['received'] for w in flow.funnel(2)), 1)


class LinkClientsMigrationTests(QuestionnaireTestCase):
    """The one-off fix for clients who came by a link before."""

    def run_it(self):
        from importlib import import_module

        from django.apps import apps

        import_module(
            'questionnaire.migrations.0004_link_clients_assigned').mark(
            apps, None)

    def test_old_link_clients_become_assigned(self):
        waiting = make_application(user=self.client_user)
        CoachClient.objects.create(client=self.client_user, coach=self.coach,
                                   source=CoachClient.Source.INVITE)
        by_admin = make_application(user=self.other_user)
        CoachClient.objects.create(client=self.other_user, coach=self.coach,
                                   source=CoachClient.Source.ADMIN)
        self.run_it()
        waiting.refresh_from_db()
        self.assertEqual(waiting.progress.stage, Stage.ASSIGNED)
        self.assertEqual(waiting.progress.coach, self.coach)
        self.assertFalse(ApplicationProgress.objects.filter(
            questionnaire=by_admin).exists())

    def test_closed_ones_stay(self):
        declined = make_application(user=self.client_user)
        flow.set_stage(declined, Stage.DECLINED, reason='дорого')
        CoachClient.objects.create(client=self.client_user, coach=self.coach,
                                   source=CoachClient.Source.INVITE)
        self.run_it()
        declined.refresh_from_db()
        self.assertEqual(declined.progress.stage, Stage.DECLINED)
