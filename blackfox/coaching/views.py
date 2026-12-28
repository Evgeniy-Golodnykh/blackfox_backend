from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import IsAdmin, IsAdminOrCoach
from coaching.access import can_view, coached_ids
from coaching.contact import contacts_of
from coaching.models import CoachClient, CoachInvite, new_code
from coaching.serializers import PublicCoachSerializer
from coaching.services import (
    OtherCoachError, assign_coach_by_admin, join_coach,
    notify_coach_of_new_client,
)
from programs.load import summaries
from questionnaire.models import Questionnaire
from questionnaire.serializers import MyQuestionnaireSerializer
from training.models import Project

User = get_user_model()

bad_code_message = 'Ссылка тренера недействительна.'
not_a_client_message = 'Присоединиться к тренеру может только клиент.'
other_coach_message = ('Вы уже занимаетесь с другим тренером. Чтобы '
                       'перейти, напишите администратору.')


def invite_links(invite):
    base = settings.APP_BASE_URL.rstrip('/')
    return {
        'code': invite.code,
        'url': f'{base}/join/{invite.code}',
        'bot_url': f'https://t.me/{settings.TELEGRAM_BOT_USERNAME}'
                   f'?start=join_{invite.code}',
    }


class MyInviteView(APIView):
    """GET /api/coach/invite/ — the coach's link (made on first ask).
    POST — a new code; the previous link stops working."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get(self, request):
        invite, _ = CoachInvite.objects.get_or_create(coach=request.user)
        return Response(invite_links(invite))

    def post(self, request):
        invite, _ = CoachInvite.objects.get_or_create(coach=request.user)
        invite.code = new_code()
        invite.save(update_fields=['code'])
        return Response(invite_links(invite))


class InviteCardView(APIView):
    """GET /api/coach/invite/<code>/ — public: whose link this is, for the
    join page before anyone signs in."""

    permission_classes = (AllowAny,)
    authentication_classes = ()

    def get(self, request, code):
        invite = CoachInvite.objects.select_related(
            'coach__coach_profile').filter(code=code).first()
        if invite is None or not invite.coach.is_active:
            return Response({'detail': bad_code_message},
                            status=status.HTTP_404_NOT_FOUND)
        return Response(PublicCoachSerializer(
            invite.coach, context={'request': request}).data)


class JoinView(APIView):
    """POST /api/coach/join/ {"code": …} — the signed-in client joins the
    coach whose link it is."""

    permission_classes = (IsAuthenticated,)

    def post(self, request):
        if request.user.role != User.Roles.USER:
            return Response({'detail': not_a_client_message},
                            status=status.HTTP_403_FORBIDDEN)
        code = str(request.data.get('code', ''))[:16]
        invite = CoachInvite.objects.select_related('coach').filter(
            code=code, coach__is_active=True).first()
        if invite is None:
            return Response({'detail': bad_code_message},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            new = join_coach(request.user, invite.coach)
        except OtherCoachError:
            return Response({'detail': other_coach_message},
                            status=status.HTTP_409_CONFLICT)
        if new:
            notify_coach_of_new_client(invite.coach, request.user)
        coach = invite.coach
        return Response({'coach': {
            'username': coach.username,
            'first_name': coach.first_name,
            'last_name': coach.last_name,
        }, 'joined': new})


def course_progress(user):
    from course.progress import progress_of

    progress = progress_of(user)
    return ({'read': progress[0], 'total': progress[1]}
            if progress else None)


class MyClientsView(APIView):
    """GET /api/coach/clients/ — the coach's clients: with a plan
    ("active") or joined and waiting for one ("waiting"). Newest first.
    An admin may pass ?coach=<username>."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get(self, request):
        coach = request.user
        if request.user.is_admin and request.query_params.get('coach'):
            coach = get_object_or_404(User,
                                      username=request.query_params['coach'])
        ids = coached_ids(coach)
        with_project = set(Project.objects.filter(
            user_id__in=ids).values_list('user_id', flat=True))
        joined = dict(CoachClient.objects.filter(
            client_id__in=ids).values_list('client_id', 'joined_at'))
        questionnaires = dict(Questionnaire.objects.filter(
            user_id__in=ids).order_by('created_at').values_list(
            'user_id', 'id'))
        users = User.objects.filter(pk__in=ids)
        contacts = contacts_of(list(ids))
        training = summaries(ids, timezone.localdate(), coach)
        rows = [{
            'id': u.pk,
            'username': u.username,
            'first_name': u.first_name,
            'last_name': u.last_name,
            'image': request.build_absolute_uri(u.image.url)
            if u.image else None,
            'gender': u.gender,
            'fatsecret_account': bool(u.fatsecret_token),
            'status': 'active' if u.pk in with_project else 'waiting',
            'is_active': u.is_active,
            'joined_at': joined[u.pk].isoformat() if u.pk in joined else None,
            'questionnaire': questionnaires.get(u.pk),
            'course': course_progress(u),
            'contact': contacts[u.pk],
            'training': training[u.pk],
        } for u in users]
        rows.sort(key=lambda r: (r['status'] != 'waiting',
                                 r['joined_at'] or ''), reverse=False)
        return Response(rows)


class ClientsPanelView(APIView):
    """GET /api/clients/panel/ — the clients panel: one row a client with
    the week, the weight, the food, the goal, the workouts and the
    signals. The admin sees every client, a coach their own."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get(self, request):
        from coaching.panel import panel_rows

        return Response(panel_rows(request.user))


class SummaryView(APIView):
    """GET /api/coach/summary/?days=30 — «Сводка»: the coach's clients as
    a whole, on nutrition and on training."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get(self, request):
        from coaching.summary import PERIODS, summary

        try:
            days = int(request.query_params.get('days', 30))
        except ValueError:
            days = 30
        return Response(summary(request.user,
                                days if days in PERIODS else 30))


class ClientQuestionnaireView(APIView):
    """GET /api/coach/clients/<username>/questionnaire/ — the client's
    latest application, for their coach (and admins)."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get(self, request, username):
        client = get_object_or_404(User, username=username)
        if not can_view(request.user, client):
            return Response(status=status.HTTP_403_FORBIDDEN)
        questionnaire = Questionnaire.objects.filter(
            user=client).order_by('-created_at').first()
        if questionnaire is None:
            return Response({'detail': 'Анкеты нет.'},
                            status=status.HTTP_404_NOT_FOUND)
        return Response(MyQuestionnaireSerializer(questionnaire).data)


class CoachesView(APIView):
    """GET /api/coaches/ — public list of coaches for «Онлайн-программы»:
    profile and how many clients they lead, never e-mails."""

    permission_classes = (AllowAny,)
    authentication_classes = ()

    def get(self, request):
        coaches = User.objects.filter(
            role=User.Roles.COACH, is_active=True,
        ).select_related('coach_profile').annotate(
            clients_count=Count('project_coach', distinct=True)
            + Count('coach_clients', filter=Q(
                coach_clients__client__project_user__isnull=True),
                distinct=True),
        ).order_by('first_name')
        data = []
        for coach in coaches:
            row = PublicCoachSerializer(coach,
                                        context={'request': request}).data
            row['clients_count'] = coach.clients_count
            data.append(row)
        return Response(data)


def assigned_to(coach):
    """Applications the admin gave this coach, whose sender has no account
    yet (with an account they're in the coach's clients instead)."""

    from questionnaire import flow
    from questionnaire.models import ApplicationProgress

    return Questionnaire.objects.filter(
        progress__coach=coach,
        progress__stage=ApplicationProgress.Stage.ASSIGNED,
        user__isnull=True,
    ).exclude(**flow.archived_filter()).select_related('progress')


def application_row(questionnaire, with_answers=False):
    row = {
        'id': questionnaire.pk,
        'created_at': questionnaire.created_at.isoformat(),
        'assigned_at': (questionnaire.progress.assigned_at.isoformat()
                        if questionnaire.progress.assigned_at else None),
        'name': str((questionnaire.answers or {}).get('full_name') or ''),
        'contact': str((questionnaire.answers or {}).get('contact') or ''),
        'note': questionnaire.note,
    }
    if with_answers:
        from questionnaire import invites

        progress = questionnaire.progress
        row['version'] = questionnaire.version
        row['answers'] = questionnaire.answers
        row['from_telegram'] = bool(progress.telegram_id)
        row['invite'] = invites.invite_data(questionnaire)
        row['maybe_user'] = invites.maybe_registered(questionnaire)
    return row


class MyApplicationsView(APIView):
    """GET /api/coach/applications/ — applications assigned to the coach
    by the admin, not yet signed up. Oldest first: answer them in order."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get(self, request):
        rows = [application_row(q) for q in
                assigned_to(request.user).order_by('created_at')]
        return Response(rows)


class MyApplicationView(APIView):
    """GET /api/coach/applications/<id>/ — one of them, with the answers.
    POST …/invite/ — a one-time sign-up link for the sender."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get(self, request, pk):
        questionnaire = get_object_or_404(assigned_to(request.user), pk=pk)
        return Response(application_row(questionnaire, with_answers=True))


class MyApplicationInviteView(APIView):
    """POST …/invite/ — a new link ({"via": "bot"} — the bot sends it)."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def post(self, request, pk):
        from questionnaire.views import send_invite

        questionnaire = get_object_or_404(assigned_to(request.user), pk=pk)
        return Response(send_invite(questionnaire, request))


class MyApplicationInviteSentView(APIView):
    """POST …/invite-sent/ {"via"} — the coach sent the link by hand."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def post(self, request, pk):
        from questionnaire.views import mark_invite_sent

        questionnaire = get_object_or_404(assigned_to(request.user), pk=pk)
        return mark_invite_sent(questionnaire, request)


class MyApplicationLinkView(APIView):
    """POST …/link/ {"user"} — the sender already has an account."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def post(self, request, pk):
        from questionnaire.views import link_existing

        questionnaire = get_object_or_404(assigned_to(request.user), pk=pk)
        return link_existing(questionnaire, request)


class AssignCoachView(APIView):
    """POST /api/coach/assign/ {"client": …, "coach": …} — admin: put a
    client with a coach (also without a questionnaire). The coach is told
    in Telegram; a client whose plan another coach leads is refused (409).
    """

    permission_classes = (IsAuthenticated, IsAdmin)

    def post(self, request):
        client = User.objects.filter(
            username=str(request.data.get('client', '')),
            role=User.Roles.USER).first()
        coach = User.objects.filter(
            username=str(request.data.get('coach', '')),
            role=User.Roles.COACH, is_active=True).first()
        if client is None or coach is None:
            return Response({'detail': 'Нет такого клиента или тренера.'},
                            status=status.HTTP_400_BAD_REQUEST)
        with_plan = bool(request.data.get('with_plan'))
        try:
            changed = assign_coach_by_admin(client, coach, with_plan)
        except OtherCoachError:
            return Response(
                {'detail': 'План клиента ведёт другой тренер — смените '
                           'тренера в проекте.'},
                status=status.HTTP_409_CONFLICT)
        return Response({'client': client.username, 'coach': coach.username,
                         'changed': changed})


class AttentionView(APIView):
    """GET /api/coach/attention/ — the coach's clients who need a word
    today (no food for 3 days, over the calories, weight stalled, bad
    check-ins, waiting for a plan), most urgent first. An admin may pass
    ?coach=<username>."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get(self, request):
        from coaching.attention import attention_for

        coach = request.user
        if request.user.is_admin and request.query_params.get('coach'):
            coach = get_object_or_404(User,
                                      username=request.query_params['coach'])
        return Response(attention_for(coach))


def comment_row(comment):
    from coaching.comments import coach_name

    return {
        'date': comment.date.isoformat(),
        'text': comment.text,
        'coach': coach_name(comment),
        'updated_at': comment.updated_at.isoformat(),
    }


class DayCommentsView(APIView):
    """GET /api/day-comments/?user=<username> — the coach's comments on a
    client's days, last 14 days, newest first. The client reads their own;
    their coach and admins — theirs."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        from coaching.access import target_user
        from coaching.comments import oldest_kept
        from coaching.models import DayComment

        if request.query_params.get('written'):
            return Response(DayComment.objects.filter(
                coach=request.user, date__gte=oldest_kept()).exists())
        client = target_user(request)
        comments = DayComment.objects.filter(
            client=client, date__gte=oldest_kept()).select_related('coach')
        return Response([comment_row(c) for c in comments])


class DayCommentView(APIView):
    """PUT /api/day-comments/<username>/<date>/ {"text": …} — the coach
    (or an admin) writes or edits the comment on that day; empty text
    deletes it. DELETE removes it. Only the last 14 days, not the future."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def target(self, request, username, date):
        from datetime import date as date_type

        from coaching.comments import oldest_kept

        client = get_object_or_404(User, username=username,
                                   role=User.Roles.USER)
        if not can_view(request.user, client):
            return None, None, Response(status=status.HTTP_403_FORBIDDEN)
        try:
            day = date_type.fromisoformat(date)
        except ValueError:
            day = None
        if day is None or not oldest_kept() <= day <= timezone.localdate():
            return None, None, Response(
                {'detail': 'Комментарий можно оставить только к дню за '
                           'последние две недели.'},
                status=status.HTTP_400_BAD_REQUEST)
        return client, day, None

    def put(self, request, username, date):
        from coaching.comments import deliver_now
        from coaching.models import DayComment

        client, day, error = self.target(request, username, date)
        if error:
            return error
        text = str(request.data.get('text', '')).strip()[:1000]
        if not text:
            DayComment.objects.filter(client=client, date=day).delete()
            return Response(status=status.HTTP_204_NO_CONTENT)
        comment, _ = DayComment.objects.update_or_create(
            client=client, date=day,
            defaults={'text': text, 'coach': request.user})
        deliver_now(comment)
        return Response(comment_row(comment))

    def delete(self, request, username, date):
        from coaching.models import DayComment

        client, day, error = self.target(request, username, date)
        if error:
            return error
        DayComment.objects.filter(client=client, date=day).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


bad_friend_link_message = 'Ссылка-приглашение недействительна.'


class FriendsView(APIView):
    """GET /api/friends/ — «Приведи друга»: the client's personal link, the
    coach a friend will get, and who has come so far."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        from coaching.access import coach_of
        from coaching.friends import (
            bot_link_for, code_for, friends_of, link_for,
        )

        user = request.user
        if user.role != User.Roles.USER:
            return Response({'detail': not_a_client_message},
                            status=status.HTTP_403_FORBIDDEN)
        coach = coach_of(user)
        friends = friends_of(user)
        return Response({
            'code': code_for(user),
            'url': link_for(user),
            'bot_url': bot_link_for(user),
            'coach': ({'first_name': coach.first_name,
                       'last_name': coach.last_name} if coach else None),
            'count': len(friends),
            'active': sum(f['status'] == 'active' for f in friends),
            'friends': friends,
        })


class FriendInviteView(APIView):
    """GET /api/friends/invite/<code>/ — public: who invites, and their
    coach, for the friend's page before they sign up."""

    permission_classes = (AllowAny,)
    authentication_classes = ()

    def get(self, request, code):
        from coaching.access import coach_of
        from coaching.friends import user_from_code

        inviter = user_from_code(code)
        if inviter is None:
            return Response({'detail': bad_friend_link_message},
                            status=status.HTTP_404_NOT_FOUND)
        coach = coach_of(inviter)
        return Response({
            'name': inviter.first_name or 'Ваш друг',
            'coach': (PublicCoachSerializer(
                coach, context={'request': request}).data
                if coach and coach.is_active else None),
        })


class FriendJoinView(APIView):
    """POST /api/friends/join/ {"code": …} — the friend, just signed up,
    is counted for the inviter and joins the inviter's coach."""

    permission_classes = (IsAuthenticated,)

    def post(self, request):
        from coaching.friends import (
            NotAllowedError, join_inviters_coach, notify_inviter, record,
            user_from_code,
        )

        inviter = user_from_code(request.data.get('code'))
        if inviter is None:
            return Response({'detail': bad_friend_link_message},
                            status=status.HTTP_400_BAD_REQUEST)
        if request.user.role != User.Roles.USER:
            return Response({'joined': False, 'coach': None})
        try:
            record(request.user, inviter)
        except NotAllowedError:
            return Response({'joined': False, 'coach': None})
        coach = join_inviters_coach(request.user, inviter)
        notify_inviter(inviter, request.user)
        return Response({'joined': True, 'coach': (
            {'username': coach.username, 'first_name': coach.first_name,
             'last_name': coach.last_name} if coach else None)})
