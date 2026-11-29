"""Inviting an application's sender to the app, and linking the
application to an account that already exists.

The invite is a one-time sign-up link (a new one cancels the old). From the
bot (the application came from the Mini App, so we know their Telegram) the
bot sends it itself; otherwise the admin or the coach sends it by hand and
the app marks how. An application whose sender's Telegram is already linked
to an account is linked to it at once, and when they link that Telegram
later; one whose contact names an existing client is shown as a guess for
the admin or the coach to confirm."""

import logging
import re

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from questionnaire import flow
from questionnaire.models import ApplicationInvite, Questionnaire
from questionnaire.tokens import new_claim_token

logger = logging.getLogger(__name__)
User = get_user_model()

EMAIL = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')
TG_USERNAME = re.compile(
    r'(?:^|[\s(])@([A-Za-z]\w{3,31})\b|t\.me/([A-Za-z]\w{3,31})')


def new_link(questionnaire):
    """A new one-time sign-up link; the previous one stops working."""

    token, token_hash, expires_at = new_claim_token()
    questionnaire.claim_token_hash = token_hash
    questionnaire.claim_token_expires_at = expires_at
    questionnaire.save(update_fields=['claim_token_hash',
                                      'claim_token_expires_at'])
    path = f'/signup?from=invite&claim={token}'
    return {
        'url': f'{settings.APP_BASE_URL.rstrip("/")}{path}',
        'path': path,
        'expires_at': expires_at.isoformat(),
    }


def mark_sent(questionnaire, via, by=None):
    invite, _ = ApplicationInvite.objects.update_or_create(
        questionnaire=questionnaire,
        defaults={'sent_at': timezone.now(), 'via': via, 'sent_by': by})
    return invite


def invite_text(questionnaire):
    name = str((questionnaire.answers or {}).get('full_name') or '').strip()
    hello = f'Здравствуйте, {name}!' if name else 'Здравствуйте!'
    return (f'{hello} Это Black Fox Nutrition. Чтобы тренер составил ваш '
            'план, зарегистрируйтесь — анкета подтянется сама. Если '
            'аккаунт уже есть, просто войдите. Ссылка действует 30 дней.')


def send_by_bot(questionnaire, by=None):
    """Make a link and have the bot send it to the sender. Returns
    (link, sent): not sent when the application didn't come from the bot or
    the bot can't write to them — then the link is for sending by hand."""

    from tgbot.telegram_api import SENT, send_message

    link = new_link(questionnaire)
    progress = flow.getattr_progress(questionnaire)
    telegram_id = progress.telegram_id if progress else None
    if not telegram_id:
        return link, False
    try:
        result = send_message(telegram_id, invite_text(questionnaire),
                              button=('Зарегистрироваться', link['path']))
    except Exception as err:  # the network, Telegram — never the request
        logger.warning('Invite for questionnaire %s failed: %s',
                       questionnaire.pk, type(err).__name__)
        return link, False
    if result != SENT:
        return link, False
    mark_sent(questionnaire, ApplicationInvite.Via.BOT, by)
    return link, True


def invite_data(questionnaire):
    """{"sent_at", "via", "via_label"} of the last invite, or None."""

    try:
        invite = questionnaire.invite
    except ApplicationInvite.DoesNotExist:
        return None
    return {'sent_at': invite.sent_at.isoformat(), 'via': invite.via,
            'via_label': invite.get_via_display()}


def link_to_user(questionnaire, user):
    """Link the application to a client's account (as a claim would).
    False if it's already linked or the account isn't a client's."""

    if user.role != User.Roles.USER:
        return False
    linked = Questionnaire.objects.filter(
        pk=questionnaire.pk, user__isnull=True,
    ).update(user=user, claim_token_hash='', claim_token_expires_at=None)
    if not linked:
        return False
    questionnaire.refresh_from_db()
    flow.follow_assigned_coach(questionnaire)
    return True


def link_by_telegram(user, telegram_id):
    """The client's Telegram is linked: their applications sent from the
    bot (not linked yet) become theirs. Returns how many."""

    if not telegram_id or user.role != User.Roles.USER:
        return 0
    count = 0
    for questionnaire in Questionnaire.objects.filter(
            progress__telegram_id=telegram_id, user__isnull=True):
        count += link_to_user(questionnaire, user)
    return count


def maybe_registered(questionnaire):
    """A client whose account the contact names (an e-mail, or a Telegram
    @username linked in the app) — a guess to confirm, never linked by
    itself: people type their contacts by hand. None if no such client."""

    if questionnaire.user_id is not None:
        return None
    contact = str((questionnaire.answers or {}).get('contact') or '')
    clients = User.objects.filter(role=User.Roles.USER, is_active=True)
    user = None
    emails = EMAIL.findall(contact)
    if emails:
        user = clients.filter(email__iexact=emails[0]).first()
    if user is None:
        names = [a or b for a, b in TG_USERNAME.findall(contact)]
        if names:
            user = clients.filter(
                telegram__username__iexact=names[0]).first()
    if user is None:
        return None
    full = ' '.join(p for p in (user.first_name, user.last_name) if p)
    return {'id': user.pk, 'name': full or user.username,
            'email': user.email}
