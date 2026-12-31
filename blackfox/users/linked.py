"""One person, two roles: a client who is a coach too.

The client account stays the one they sign in to (its e-mail and
password). «Я ещё и тренер» makes a coach account tied to it (owner), with
no password of its own: the app switches between the two with one tap, and
the bot writes to both in the same Telegram.

    GET  /api/users/me/linked/              — the person's other accounts
    POST /api/users/me/linked/coach/        — make the coach account
    POST /api/users/me/linked/<id>/switch/  — tokens for another of them
"""

from uuid import uuid4

from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from users.models import User

only_clients_message = (
    'Аккаунт тренера можно добавить только к аккаунту клиента.')
coach_exists_message = 'Аккаунт тренера уже есть — переключитесь на него.'
not_yours_message = 'Это не ваш аккаунт.'


def root_of(user):
    """The account the person signs in to."""

    return user.owner if user.owner_id else user


def accounts_of(user):
    """All of the person's active accounts, the sign-in one first."""

    root = root_of(user)
    linked = list(root.linked_accounts.filter(is_active=True).order_by('pk'))
    return ([root] if root.is_active else []) + linked


def free_value(field, base, make):
    """`base`, or the first of make(2), make(3)… that nobody has."""

    value, n = base, 1
    while User.objects.filter(**{field: value}).exists():
        n += 1
        value = make(n)
    return value


def coach_email(email):
    """«anna@mail.ru» → «anna+coach@mail.ru»: unique, and a letter sent
    there still reaches the same inbox."""

    local, _, domain = email.partition('@')
    local = local.split('+')[0]
    return free_value(
        'email', f'{local}+coach@{domain}',
        lambda n: f'{local}+coach{n}@{domain}')


def coach_username(username):
    base = f'{username}_coach'[:150]
    return free_value('username', base, lambda n: f'{base[:146]}{n}')


def make_coach_account(client):
    """The coach account of a client; ValueError(message) if not allowed."""

    if client.role != User.Roles.USER or client.owner_id:
        raise ValueError(only_clients_message)
    with transaction.atomic():
        # Two taps at once make one coach account, not two.
        User.objects.select_for_update().get(pk=client.pk)
        if client.linked_accounts.filter(role=User.Roles.COACH).exists():
            raise ValueError(coach_exists_message)
        coach = User(
            owner=client,
            email=coach_email(client.email),
            username=coach_username(client.username),
            first_name=client.first_name,
            last_name=client.last_name,
            gender=client.gender,
            role=User.Roles.COACH,
            is_active=True,
            email_confirmed=client.email_confirmed,
            pd_consent_at=timezone.now(),
        )
        # Signed in only through the client account.
        coach.set_unusable_password()
        coach.save()
        if client.image:
            coach.image = client.image.name
            coach.save(update_fields=['image'])
    from tgbot.services import share_telegram

    share_telegram(client)
    return coach


def describe(user, request):
    image = user.image.url if user.image else None
    return {
        'id': user.pk,
        'username': user.username,
        'role': user.role,
        'first_name': user.first_name,
        'last_name': user.last_name,
        'image': request.build_absolute_uri(image) if image else None,
    }


def tokens(user):
    refresh = RefreshToken.for_user(user)
    return {'access': str(refresh.access_token), 'refresh': str(refresh)}


def can_add_diary(user):
    return (user.is_active and user.role == User.Roles.COACH
            and not user.owner_id
            and not user.linked_accounts.filter(role=User.Roles.USER).exists())


class AddDiaryAccountView(APIView):
    permission_classes = (IsAuthenticated,)

    @transaction.atomic
    def post(self, request):
        from tgbot.services import share_telegram

        coach = User.objects.select_for_update().get(pk=request.user.pk)
        if not can_add_diary(coach):
            return Response(
                {'detail': 'Дневник уже есть или недоступен для этой роли.'},
                status=status.HTTP_400_BAD_REQUEST)
        base = coach.username[:130] + '_diary'
        # Only the owner signs in. Never send mail to a guessed alias.
        diary = User(
            owner=coach, role=User.Roles.USER,
            username=free_value('username', base, lambda n: f'{base}{n}'),
            email=f'{uuid4().hex}@diary.invalid',
            first_name=coach.first_name, last_name=coach.last_name,
            gender=coach.gender, email_confirmed=coach.email_confirmed,
            pd_consent_at=timezone.now(),
        )
        diary.set_unusable_password()
        diary.save()
        share_telegram(coach)
        return Response({**describe(diary, request), **tokens(diary)},
                        status=status.HTTP_201_CREATED)


class LinkedAccountsView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        me = request.user
        return Response({
            'accounts': [describe(u, request) for u in accounts_of(me)
                         if u.pk != me.pk],
            'can_add_diary': can_add_diary(me),
            'can_add_coach': (me.role == User.Roles.USER and not me.owner_id
                              and not me.linked_accounts.filter(
                                  role=User.Roles.COACH).exists()),
        })


class AddCoachAccountView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        try:
            coach = make_coach_account(request.user)
        except ValueError as error:
            return Response({'detail': str(error)},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response({**describe(coach, request), **tokens(coach)},
                        status=status.HTTP_201_CREATED)


class SwitchAccountView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        target = next((u for u in accounts_of(request.user) if u.pk == pk),
                      None)
        if target is None:
            return Response({'detail': not_yours_message},
                            status=status.HTTP_404_NOT_FOUND)
        return Response({**describe(target, request), **tokens(target)})
