"""«Приведи друга»: every client has a personal link …/i/<code>. A friend
who signs up by it lands with the same coach, and the client sees who came.

The code is the client's id plus a short signature — nothing stored, and
nobody can guess another client's link.
"""

from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from coaching.models import Referral

SALT = 'bfn-friend-link'
SIGN = 6
# A friend counts only if they signed up recently: an old account can't be
# "brought" by someone afterwards.
NEW_ACCOUNT = timedelta(days=7)
DIGITS = '0123456789abcdefghijklmnopqrstuvwxyz'


def base36(number):
    out = ''
    while True:
        number, rest = divmod(number, 36)
        out = DIGITS[rest] + out
        if not number:
            return out


def signature(text):
    return salted_hmac(SALT, text).hexdigest()[:SIGN]


def code_for(user):
    head = base36(user.pk)
    return head + signature(head)


def user_from_code(code):
    """The active client whose link it is, else None."""

    code = (code or '').strip().lower()[:24]
    head, sign = code[:-SIGN], code[-SIGN:]
    if not head or not constant_time_compare(sign, signature(head)):
        return None
    try:
        pk = int(head, 36)
    except ValueError:
        return None
    user_model = get_user_model()
    return user_model.objects.filter(
        pk=pk, is_active=True, role=user_model.Roles.USER).first()


def link_for(user):
    return f"{settings.APP_BASE_URL.rstrip('/')}/i/{code_for(user)}"


def bot_link_for(user):
    return (f'https://t.me/{settings.TELEGRAM_BOT_USERNAME}'
            f'?start=friend_{code_for(user)}')


def short_name(user):
    """«Анна К.» — enough for the inviter, nothing more."""

    first = user.first_name or user.username
    return f'{first} {user.last_name[:1]}.' if user.last_name else first


def friends_of(user):
    from training.models import Project

    referrals = list(Referral.objects.filter(inviter=user)
                     .select_related('friend'))
    ids = [r.friend_id for r in referrals]
    active = set(Project.objects.filter(user__in=ids)
                 .values_list('user_id', flat=True))
    return [{
        'name': short_name(r.friend),
        'joined': timezone.localdate(r.created_at).isoformat(),
        'status': 'active' if r.friend_id in active else 'waiting',
    } for r in referrals]


class NotAllowedError(Exception):
    """The friend can't be counted (self, already counted, old account)."""


def record(friend, inviter, now=None):
    """Count the friend for the inviter. NotAllowedError if they can't be."""

    now = now or timezone.now()
    if (inviter.pk == friend.pk
            or Referral.objects.filter(friend=friend).exists()
            or friend.date_joined < now - NEW_ACCOUNT):
        raise NotAllowedError
    return Referral.objects.create(inviter=inviter, friend=friend)


def join_inviters_coach(friend, inviter):
    """The friend goes to the inviter's coach, if there is one and the
    friend has no other. The coach's name, or None."""

    from coaching.access import coach_of
    from coaching.services import OtherCoachError, join_coach

    coach = coach_of(inviter)
    if coach is None or not coach.is_active:
        return None
    try:
        new = join_coach(friend, coach)
    except OtherCoachError:
        return None
    if new:
        notify_coach(coach, friend, inviter)
    return coach


def came(user):
    return 'пришла' if user.gender == 'female' else 'пришёл'


def notify_coach(coach, friend, inviter):
    from tgbot import onboarding

    def build(_coach):
        return (
            f'Новый клиент: {short_name(friend)} 🎉\n\n'
            f'{came(friend).capitalize()} по приглашению вашего клиента '
            f'{short_name(inviter)}. В «Моих клиентах» со статусом «Ждёт '
            'плана» — откройте анкету и составьте план.',
            onboarding.keyboard([onboarding.web_app('Мои клиенты',
                                                    '/clients')]),
        )

    onboarding.send_later(coach, build)


def notify_inviter(inviter, friend):
    from tgbot import onboarding

    name = short_name(friend)

    def build(_inviter):
        return (
            f'{name} {came(friend)} по вашей ссылке 🎉\n\n'
            'Спасибо, что зовёте друзей — вместе держать режим проще.',
            onboarding.keyboard([onboarding.web_app('Мои друзья',
                                                    '/more/friends')]),
        )

    onboarding.send_later(inviter, build)
