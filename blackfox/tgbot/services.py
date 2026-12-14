from django.db import IntegrityError, transaction

from tgbot.models import TelegramAccount
from tgbot.onboarding import start_settings


class TelegramTakenError(Exception):
    """This Telegram account belongs to another user."""


def link_telegram(user, telegram_id, username=''):
    """Link (or re-link) the user's Telegram account. Returns (account,
    first_time) — first_time when this user had no Telegram linked before.

    One Telegram account per person and one person per Telegram account:
    a user who links a new one replaces the old link (on all of the
    person's accounts); a Telegram account already linked to someone else
    is refused, never moved.
    """

    from users.linked import accounts_of

    username = (username or '')[:64]
    mine = [u.pk for u in accounts_of(user)] or [user.pk]
    with transaction.atomic():
        taken = TelegramAccount.objects.filter(
            telegram_id=telegram_id,
        ).exclude(user_id__in=mine).exists()
        if taken:
            raise TelegramTakenError
        first_time = not TelegramAccount.objects.filter(user=user).exists()
        try:
            account, _ = TelegramAccount.objects.update_or_create(
                user=user,
                defaults={
                    'telegram_id': telegram_id,
                    'username': username,
                    'can_write': True,
                },
            )
        except IntegrityError:  # linked elsewhere at the same moment
            raise TelegramTakenError
        if first_time:
            start_settings(user)
        share_telegram(user)
    # Applications they sent from the bot before having (or linking) an
    # account become theirs.
    from questionnaire.invites import link_by_telegram

    transaction.on_commit(lambda: link_by_telegram(user, telegram_id))
    return account, first_time


def share_telegram(user):
    """The person's Telegram on each of their accounts (a client who is a
    coach too): the bot writes to both roles in the same chat."""

    from users.linked import accounts_of

    accounts = accounts_of(user)
    if len(accounts) < 2:
        return
    source = (TelegramAccount.objects.filter(user=user).first()
              or TelegramAccount.objects.filter(
                  user__in=accounts).order_by('-linked_at').first())
    if source is None:
        return
    for other in accounts:
        if other.pk == source.user_id:
            continue
        _, created = TelegramAccount.objects.update_or_create(
            user=other,
            defaults={'telegram_id': source.telegram_id,
                      'username': source.username,
                      'can_write': source.can_write},
        )
        if created:
            start_settings(other)


def account_for(telegram_id):
    """Whose message this is: the account the person signs in to first
    (a client who is a coach too is answered as the client)."""

    from django.db.models import F

    return (TelegramAccount.objects.select_related('user')
            .filter(telegram_id=telegram_id)
            .order_by(F('user__owner').asc(nulls_first=True), 'pk').first())
