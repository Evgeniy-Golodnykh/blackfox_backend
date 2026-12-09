"""Tell the admins' chat about every new account — clients and coaches —
with where they came from; a client with nobody to lead them asks for a
coach to be assigned.

Not at sign-up itself: the account is inactive until the e-mail is
confirmed, and a questionnaire sent before sign-up is linked only after
the first login. Cron looks half an hour later, once per account."""

import logging
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from coaching.models import CoachClient, NewClientNotice, Referral

logger = logging.getLogger(__name__)
User = get_user_model()

WAIT = timedelta(minutes=30)
# Older sign-ups aren't announced — they predate this notice.
LOOK_BACK = timedelta(days=7)
SHOWN = 10


def clients_to_announce(now=None):
    """The confirmed accounts (clients and coaches) not announced yet."""

    now = now or timezone.now()
    return list(User.objects.filter(
        role__in=(User.Roles.USER, User.Roles.COACH),
        is_active=True,
        date_joined__lte=now - WAIT,
        date_joined__gte=now - LOOK_BACK,
        new_client_notice__isnull=True,
    ).order_by('date_joined'))


def name_of(user):
    name = ' '.join(p for p in (user.first_name, user.last_name) if p)
    return name or user.username


def origin_of(user, base):
    """Where a client came from, and what the admin should do."""

    from questionnaire.models import Questionnaire
    from training.models import Project

    referral = (Referral.objects.select_related('inviter')
                .filter(friend=user).first())
    link = (CoachClient.objects.select_related('coach')
            .filter(client=user).first())
    if referral:
        source = f'Пришёл по приглашению друга: {name_of(referral.inviter)}'
    elif link and link.source == CoachClient.Source.INVITE:
        source = f'По ссылке тренера: {name_of(link.coach)}'
    elif Questionnaire.objects.filter(user=user).exists():
        source = 'С анкетой'
    else:
        source = 'Без анкеты'
    if link or Project.objects.filter(user=user).exists():
        return source
    return (f'{source}, без тренера\n'
            f'Назначьте тренера: {base}/users/{user.username}')


def message_for(users):
    base = settings.APP_BASE_URL.rstrip('/')
    lines = [f'Новые пользователи: {len(users)}' if len(users) > 1
             else 'Новый пользователь']
    for user in users[:SHOWN]:
        coach = user.role == User.Roles.COACH
        lines.append(f'\n{"🏋️ Тренер" if coach else "👤 Клиент"}: '
                     f'{name_of(user)} (@{user.username})\n{user.email}')
        lines.append(f'{base}/users/{user.username}' if coach
                     else origin_of(user, base))
    if len(users) > SHOWN:
        lines.append(f'\n…и ещё {len(users) - SHOWN}')
    return '\n'.join(lines)


def announce_new_clients(now=None):
    """Cron: one message to the admin chat; each account only once."""

    from tgbot.telegram_api import SENT, send_message

    users = clients_to_announce(now)
    chat_id = settings.TELEGRAM_NOTIFY_CHAT_ID
    if not users or not chat_id:
        return 0
    if send_message(chat_id, message_for(users)) != SENT:
        return 0
    NewClientNotice.objects.bulk_create(
        [NewClientNotice(client=user) for user in users],
        ignore_conflicts=True,
    )
    return len(users)
