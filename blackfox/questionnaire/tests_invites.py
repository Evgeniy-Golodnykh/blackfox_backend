from unittest import mock

from django.test import override_settings
from django.utils import timezone

from coaching.models import CoachClient
from questionnaire import flow
from questionnaire.models import (
    ApplicationInvite, ApplicationProgress, Questionnaire,
)
from questionnaire.tests import ANSWERS, QuestionnaireTestCase
from questionnaire.tests_flow import make_application
from tgbot.models import TelegramAccount
from tgbot.services import link_telegram
from tgbot.telegram_api import BLOCKED, SENT
from tgbot.tests import BOT_TOKEN, TG_ID, make_init_data

URL = '/api/questionnaire/{}/'


def with_contact(contact):
    return Questionnaire.objects.create(
        version=2, answers={**ANSWERS, 'contact': contact},
        consent_at=timezone.now())


def from_bot(**extra):
    application = make_application(**extra)
    ApplicationProgress.objects.create(questionnaire=application,
                                       telegram_id=TG_ID)
    return application


@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN)
@mock.patch('questionnaire.flow.notify_coach_of_application')
class InviteTests(QuestionnaireTestCase):
    """The invite's status, sending it with the bot and marking the ones
    sent by hand."""

    def setUp(self):
        super().setUp()
        self.client.force_authenticate(self.admin)

    def post(self, application, path, data=None):
        return self.client.post(URL.format(application.pk) + path,
                                data or {}, format='json')

    @mock.patch('tgbot.telegram_api.send_message', return_value=SENT)
    def test_the_bot_sends_it(self, send, _):
        application = from_bot()
        data = self.post(application, 'invite/', {'via': 'bot'}).json()
        self.assertTrue(data['sent'])
        self.assertEqual(data['invite']['via'], 'bot')
        chat, text = send.call_args[0][:2]
        self.assertEqual(chat, TG_ID)
        self.assertIn('Иван Иванов', text)
        label, path = send.call_args[1]['button']
        self.assertEqual(path, data['path'])
        self.assertEqual(self.client.get(URL.format(application.pk))
                         .json()['invite']['via_label'], 'ботом в Telegram')

    @mock.patch('tgbot.telegram_api.send_message', return_value=BLOCKED)
    def test_blocked_bot_leaves_the_link_to_send_by_hand(self, send, _):
        application = from_bot()
        data = self.post(application, 'invite/', {'via': 'bot'}).json()
        self.assertFalse(data['sent'])
        self.assertIsNone(data['invite'])
        self.assertIn('/signup?from=invite&claim=', data['url'])
        marked = self.post(application, 'invite-sent/', {'via': 'sms'})
        self.assertEqual(marked.json()['invite']['via'], 'sms')
        self.assertEqual(self.post(application, 'invite-sent/',
                                   {'via': 'pigeon'}).status_code, 400)

    def test_not_from_the_bot_isnt_sent_by_it(self, _):
        application = make_application()
        data = self.post(application, 'invite/', {'via': 'bot'}).json()
        self.assertFalse(data['sent'])
        self.assertFalse(ApplicationInvite.objects.exists())

    def test_coach_sends_and_marks_their_own(self, _):
        application = from_bot()
        flow.assign_coach(application, self.coach)
        self.client.force_authenticate(self.coach)
        base = f'/api/coach/applications/{application.pk}/'
        self.client.post(base + 'invite/', {}, format='json')
        self.client.post(base + 'invite-sent/', {'via': 'share'},
                         format='json')
        row = self.client.get(base).json()
        self.assertTrue(row['from_telegram'])
        self.assertEqual(row['invite']['via'], 'share')


@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN)
@mock.patch('questionnaire.flow.notify_coach_of_application')
class AlreadyRegisteredTests(QuestionnaireTestCase):
    """An application from someone who already has an account."""

    @mock.patch('questionnaire.serializers.reply_to_applicant')
    @mock.patch('questionnaire.serializers.notify_new_questionnaire')
    def test_sent_from_a_linked_telegram_is_theirs_at_once(self, *_):
        TelegramAccount.objects.create(user=self.client_user,
                                       telegram_id=TG_ID)
        with self.captureOnCommitCallbacks(execute=True):
            self.submit(tg_init_data=make_init_data())
        self.assertEqual(Questionnaire.objects.get().user, self.client_user)

    def test_linking_telegram_later_takes_the_bot_applications(self, _):
        application = from_bot()
        flow.assign_coach(application, self.coach)
        with self.captureOnCommitCallbacks(execute=True):
            link_telegram(self.client_user, TG_ID)
        application.refresh_from_db()
        self.assertEqual(application.user, self.client_user)
        # The assigned coach gets them as a client.
        self.assertTrue(CoachClient.objects.filter(
            client=self.client_user, coach=self.coach).exists())

    def test_a_coach_telegram_takes_nothing(self, _):
        application = from_bot()
        with self.captureOnCommitCallbacks(execute=True):
            link_telegram(self.coach, TG_ID)
        application.refresh_from_db()
        self.assertIsNone(application.user)

    def test_guess_by_email_or_telegram_then_link(self, _):
        self.client.force_authenticate(self.admin)
        by_mail = with_contact('Пишите на Client@Example.com')
        guess = self.client.get(URL.format(by_mail.pk)).json()['maybe_user']
        self.assertEqual(guess['id'], self.client_user.pk)
        TelegramAccount.objects.create(user=self.other_user,
                                       telegram_id=5, username='Ivan_Fox')
        by_tg = with_contact('@ivan_fox')
        self.assertEqual(self.client.get(URL.format(by_tg.pk))
                         .json()['maybe_user']['id'], self.other_user.pk)
        nobody = make_application()  # '@ivan' — no such account
        self.assertIsNone(self.client.get(URL.format(nobody.pk))
                          .json()['maybe_user'])

        linked = self.client.post(URL.format(by_mail.pk) + 'link/',
                                  {'user': self.client_user.pk},
                                  format='json')
        self.assertEqual(linked.status_code, 200, linked.content)
        by_mail.refresh_from_db()
        self.assertEqual(by_mail.user, self.client_user)
        self.assertIsNone(self.client.get(URL.format(by_mail.pk))
                          .json()['maybe_user'])
        again = self.client.post(URL.format(by_mail.pk) + 'link/',
                                 {'user': self.other_user.pk}, format='json')
        self.assertEqual(again.status_code, 400)
        coach = self.client.post(URL.format(by_tg.pk) + 'link/',
                                 {'user': self.coach.pk}, format='json')
        self.assertEqual(coach.status_code, 400)
