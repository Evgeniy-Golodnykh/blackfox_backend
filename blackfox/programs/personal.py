"""A coach's personal program for one client: the coach writes it a week
or two ahead, the client sees it at once (day by day, or the whole
week), and under each workout they talk. Any coach may lead one; the
client is one of the coach's own, or found by e-mail. The coach sees
only this program of the client: its days, diary and comments — not the
client's food or weight (unless they also lead the client's nutrition)."""

import logging
import re
import secrets
import threading
from datetime import date, timedelta

from programs.drafts import publishes_draft
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, F, Max, OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import IsAdminOrCoach
from course.progress import local_today
from programs.access import (
    current_day, day_date, day_number, day_state, last_open_day,
    personal_of,
)
from programs.models import (
    PersonalProgram, ProgramAuthor, ProgramDay, ProgramEnrollment,
    ProgramSchedule, TrainingProgram, WorkoutComment, WorkoutLog,
)

User = get_user_model()
logger = logging.getLogger(__name__)

DEFAULT_TITLE = 'Персональная программа'
START_RANGE_DAYS = 120
# The coach hears once a day when fewer written days than this are left.
ALERT_DAYS = 3

no_client_message = 'Укажите клиента или его e-mail.'
not_found_message = ('Пользователь с таким e-mail не найден. Попросите '
                     'клиента зарегистрироваться в приложении.')
not_client_message = 'Программу можно составить только клиенту.'
exists_message = 'У этого клиента уже есть ваша персональная программа.'
bad_start_message = (f'Дата старта — не раньше чем {START_RANGE_DAYS} дней '
                     f'назад и не позже чем через {START_RANGE_DAYS}.')
empty_message = 'Напишите комментарий.'
not_personal_message = 'Комментарии есть только у персональных программ.'
not_yours_message = 'Это не ваша программа.'
bad_shift_message = 'Выберите, с какого дня и на сколько дней сдвинуть план.'
nothing_to_shift_message = ('С этого дня нет тренировок, которые можно '
                            'сдвинуть.')
shift_start_message = 'Раньше старта программы сдвинуть нельзя.'
shift_far_message = 'Так далеко сдвинуть нельзя: программа — до двух лет.'


def name_of(user):
    full = ' '.join(p for p in (user.first_name, user.last_name) if p)
    return full or user.username


def person_card(user, request):
    return {
        'id': user.pk,
        'username': user.username,
        'name': name_of(user),
        'image': (request.build_absolute_uri(user.image.url)
                  if getattr(user, 'image', None) else None),
    }


def path_of(program, day=None):
    """The way into the program in the app («personal» stands for the
    shop's direction in the route)."""

    base = f'/more/online-programs/personal/{program.slug}'
    return f'{base}/days/{day}' if day else f'{base}/days'


def coach_path(program):
    return f'/clients/training/{program.slug}'


def send_in_background(user, text, button, *, wait=False):
    """A bot message to one person, without making the request wait."""

    from tgbot.models import TelegramAccount
    from tgbot.telegram_api import send_message

    chat = (TelegramAccount.objects.filter(user=user, user__is_active=True,
                                           can_write=True)
            .values_list('telegram_id', flat=True).first())
    if not chat:
        return False

    if wait:
        # Cron may mark a day as notified only after Telegram accepts it.
        from tgbot.telegram_api import SENT
        return send_message(chat, text, button=button) == SENT

    def send():
        try:
            send_message(chat, text, button=button)
        except Exception as err:
            logger.warning('Personal program message failed: %s',
                           type(err).__name__)

    threading.Thread(target=send, daemon=True).start()
    return True


def validated_term(data, start, personal=None):
    try:
        return parse_term(data, start, personal)
    except ValueError as exc:
        raise ValidationError({'detail': str(exc)})


def apply_term(personal, data, start):
    start = start or enrollment_for(personal).started_on
    term = validated_term(data, start, personal)
    if personal.access_until != term['access_until']:
        personal.reminded_until = None
    for field, value in term.items():
        setattr(personal, field, value)


def parse_term(data, start, personal=None):
    old = personal.term() if personal else {}
    end = data.get('access_until', old.get('access_until'))
    if isinstance(end, str):
        try:
            end = date.fromisoformat(end)
        except ValueError:
            raise ValueError('Укажите дату окончания.')
    if end is not None and (not isinstance(end, date) or end < start):
        raise ValueError('Окончание не может быть раньше старта.')
    days = data.get('reminder_days', old.get('reminder_days'))
    if days is not None and (type(days) is not int or not 0 <= days <= 365):
        raise ValueError('Укажите от 0 до 365 дней.')
    close = data.get('auto_close', old.get('auto_close', True))
    if type(close) is not bool:
        raise ValueError('Проверьте настройку автозакрытия.')
    return dict(access_until=end, auto_close=close,
                reminder_days=days if end else None)


def parse_date(raw, today):
    if not raw:
        return today
    try:
        chosen = date.fromisoformat(str(raw))
    except ValueError:
        return None
    if abs((chosen - today).days) > START_RANGE_DAYS:
        return None
    return chosen


def enrollment_for(personal):
    return ProgramEnrollment.objects.get(user=personal.client,
                                         program=personal.program)


def unread_for(viewer, programs):
    """{program id: comments the viewer hasn't read} in these programs."""

    return dict(WorkoutComment.objects.filter(
        day__program__in=programs, read_at__isnull=True,
    ).exclude(author=viewer).values('day__program').annotate(
        n=Count('id')).values_list('day__program', 'n'))


def summary(personal, request, today, unread=None):
    """A row of the coach's list."""

    program = personal.program
    enrollment = enrollment_for(personal)
    last_day = program.days.aggregate(last=Max('day'))['last']
    last_done = (WorkoutLog.objects.filter(user=personal.client,
                                           day__program=program)
                 .aggregate(last=Max('done_on'))['last'])
    return {
        'slug': program.slug,
        'title': program.title,
        'client': person_card(personal.client, request),
        'status': personal.status,
        'opens': personal.opens,
        **personal.term(),
        'starts_on': enrollment.started_on,
        'current_day': current_day(enrollment, today),
        # The date of the last written workout (None — nothing yet).
        'written_until': (day_date(enrollment, last_day)
                          if last_day else None),
        'last_done': last_done,
        'unread': (unread or {}).get(program.pk, 0),
    }


def detail(personal, request, today):
    """The coach's page: every day with the client's entry and the talk."""

    program = personal.program
    enrollment = enrollment_for(personal)
    logs = {log.day_id: log for log in WorkoutLog.objects.filter(
        user=personal.client, day__program=program)}
    latest = {
        day: (author, text)
        for day, author, text in WorkoutComment.objects.filter(
            day__program=program).order_by('id')
        .values_list('day_id', 'author_id', 'text')
    }

    def waiting(day):
        if day in latest:
            author, text = latest[day]
            return text if author == personal.client_id else None
        if day in logs:
            return next((x['question'] for x in logs[day].exercises
                         if x['question']), None)
        return None

    counts = {row['day']: row for row in WorkoutComment.objects.filter(
        day__program=program).values('day').annotate(
        total=Count('id'),
        unread=Count('id', filter=Q(read_at__isnull=True)
                     & ~Q(author=request.user)))}
    data = summary(personal, request, today,
                   unread_for(request.user, [program]))
    data.update({
        'paused_on': personal.paused_on,
        # The last date the client sees today (None — closed).
        'open_until': (None if personal.status == personal.Status.CLOSED
                       else day_date(enrollment, last_open_day(
                           personal, enrollment, today))),
        'days': [{
            'id': d.pk, 'base': d.base, 'easy': d.easy, 'hard': d.hard,
            'minutes': d.minutes,
            'day': d.day,
            'date': day_date(enrollment, d.day),
            'title': d.title,
            'state': day_state(d.day, enrollment, today),
            'effort': d.effort,
            'waiting': waiting(d.pk),
            'log': ({'done_on': logs[d.pk].done_on,
                     'result': logs[d.pk].result,
                     'exercises': logs[d.pk].exercises,
                     'feel': logs[d.pk].feel,
                     'effort': logs[d.pk].effort,
                     'note': logs[d.pk].note} if d.pk in logs else None),
            'comments': counts.get(d.pk, {}).get('total', 0),
            'unread': counts.get(d.pk, {}).get('unread', 0),
        } for d in program.days.all()],
    })
    return data


def find_client(request):
    """(client, None) or (None, error Response)."""

    raw_id = request.data.get('client_id')
    email = str(request.data.get('email') or '').strip()
    if raw_id:
        client = User.objects.filter(pk=raw_id).first()
    elif email:
        client = User.objects.filter(email__iexact=email).first()
    else:
        return None, Response({'client': [no_client_message]},
                              status=status.HTTP_400_BAD_REQUEST)
    if client is None or not client.is_active:
        return None, Response({'email': [not_found_message]},
                              status=status.HTTP_400_BAD_REQUEST)
    if client.role != 'user' or client.pk == request.user.pk:
        return None, Response({'email': [not_client_message]},
                              status=status.HTTP_400_BAD_REQUEST)
    if raw_id and not email:
        # By id — only someone the coach already works with.
        from coaching.access import can_view

        if not can_view(request.user, client):
            return None, Response({'email': [not_found_message]},
                                  status=status.HTTP_400_BAD_REQUEST)
    return client, None


def led_by(user):
    rows = PersonalProgram.objects.select_related('program', 'client',
                                                  'coach')
    return rows if user.is_admin else rows.filter(coach=user)


class PersonalProgramsView(APIView):
    """GET /api/coach/personal/ — the coach's personal programs.
    POST {"client_id" | "email", "title", "starts_on", "opens"} — a new
    one for a client (of the coach's, or found by e-mail); the client
    hears about it in the bot."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get(self, request):
        today = local_today(request.user)
        rows = list(led_by(request.user).filter(coach=request.user))
        unread = unread_for(request.user, [p.program for p in rows])
        # Reading the thread clears unread, but does not answer the client.
        latest = WorkoutComment.objects.filter(
            day_id=OuterRef('pk')).order_by('-id').values('author_id')[:1]
        awaiting = set(ProgramDay.objects.filter(
            program_id__in=[p.program_id for p in rows]
        ).annotate(last_author=Subquery(latest)).exclude(
            last_author=None
        ).exclude(last_author=request.user.pk).values_list(
            'program_id', flat=True))
        return Response([dict(summary(p, request, today, unread),
                              awaiting_reply=p.program_id in awaiting)
                         for p in rows])

    @publishes_draft
    def post(self, request):
        client, error = find_client(request)
        if error:
            return error
        today = local_today(request.user)
        start = parse_date(request.data.get('starts_on'), today)
        if start is None:
            return Response({'starts_on': [bad_start_message]},
                            status=status.HTTP_400_BAD_REQUEST)
        term = validated_term(request.data, start)
        opens = request.data.get('opens') or PersonalProgram.Opens.DAY
        if opens not in PersonalProgram.Opens.values:
            return Response({'opens': ['day или week.']},
                            status=status.HTTP_400_BAD_REQUEST)
        title = (str(request.data.get('title') or '').strip()[:120]
                 or DEFAULT_TITLE)
        if PersonalProgram.objects.filter(coach=request.user,
                                          client=client).exists():
            return Response({'email': [exists_message]},
                            status=status.HTTP_400_BAD_REQUEST)
        week = None
        if getattr(self, 'with_week', False):
            from programs.admin_api import ImportDaySerializer

            days = request.data.get('first_week')
            if not isinstance(days, list) or not 1 <= len(days) <= 7:
                return Response(
                    {'detail': 'Добавьте от 1 до 7 занятий.'}, status=400
                )
            week = ImportDaySerializer(data=days, many=True)
            week.is_valid(raise_exception=True)
            numbers = {d['day'] for d in week.validated_data}
            if (
                len(numbers) != len(days)
                or not numbers <= set(range(1, 8))
                or any(
                    not d.get('base') or not d.get('title')
                    for d in week.validated_data
                )
            ):
                return Response(
                    {'detail': 'Проверьте дни и описания занятий.'},
                    status=400,
                )
        with transaction.atomic():
            program = TrainingProgram.objects.create(
                slug=f'p-{secrets.token_hex(5)}', title=title,
                is_published=False)
            ProgramSchedule.objects.create(
                program=program, mode=ProgramSchedule.Mode.PERSONAL)
            ProgramAuthor.objects.create(program=program, user=request.user)
            ProgramEnrollment.objects.create(user=client, program=program,
                                             started_on=start)
            personal = PersonalProgram.objects.create(
                program=program, client=client, coach=request.user,
                opens=opens, **term)
            if week is not None:
                week.save(program=program)
        transaction.on_commit(lambda: send_in_background(
            client,
            f'🏋️ {name_of(request.user)} составляет для вас персональную '
            f'программу «{title}». Тренировки будут в приложении, во '
            'вкладке «Тренировки», а под каждой можно написать тренеру.',
            ('Открыть программу', path_of(program))))
        return Response(detail(personal, request, today),
                        status=status.HTTP_201_CREATED)


class FirstWeekView(PersonalProgramsView):
    http_method_names = ['post', 'options']
    with_week = True


class PersonalProgramView(APIView):
    """GET /api/coach/personal/<slug>/ — the program with the client's
    diary and the talk under each workout.
    PATCH {"title", "starts_on", "opens", "status"} — status: active,
    paused (no new workouts open from tomorrow) or closed (the client
    loses access; reopening — back to active)."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get_personal(self, request, slug):
        return get_object_or_404(led_by(request.user), program__slug=slug)

    def get(self, request, slug):
        personal = self.get_personal(request, slug)
        return Response(detail(personal, request, local_today(request.user)))

    @transaction.atomic
    def delete(self, request, slug):
        personal = get_object_or_404(
            led_by(request.user).select_for_update(), program__slug=slug)
        program = personal.program
        if (personal.status != 'closed'
                or request.data.get('title') != program.title):
            return Response({'detail': 'Закройте доступ и подтвердите '
                                       'название программы.'}, status=409)
        days = list(program.days.select_for_update())
        if (WorkoutLog.objects.filter(day__in=days).exists()
                or WorkoutComment.objects.filter(day__in=days).exists()
                or ProgramEnrollment.objects.filter(program=program)
                .exclude(user=personal.client).exists()):
            return Response({'detail': 'У программы есть история или другие '
                                       'участники. Оставьте доступ закрытым.'},
                            status=409)
        program.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def patch(self, request, slug):
        personal = self.get_personal(request, slug)
        today = local_today(request.user)
        data = request.data
        errors, start, title = patch_errors(data, today)
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)

        program = personal.program
        apply_term(personal, data, start)
        was = personal.status
        with transaction.atomic():
            if title:
                program.title = title
                program.save(update_fields=['title'])
            if (
                start is not None
                and start != enrollment_for(personal).started_on
                and WorkoutLog.objects.filter(day__program=program).exists()
            ):
                transaction.set_rollback(True)
                return Response(
                    {
                        'detail': (
                            'Есть результаты. Перенесите только будущие '
                            'занятия.'
                        )
                    },
                    status=409,
                )
            if start is not None:
                ProgramEnrollment.objects.filter(
                    user=personal.client,
                    program=program,
                ).update(started_on=start)
            if 'opens' in data:
                personal.opens = data['opens']
            if 'status' in data and data['status'] != was:
                personal.status = data['status']
                # Today's workout stays open; nothing new from tomorrow.
                personal.paused_on = (
                    today + timedelta(days=1)
                    if personal.status == PersonalProgram.Status.PAUSED
                    else None)
            personal.save()
        if was != personal.status:
            told = {
                PersonalProgram.Status.PAUSED:
                    'поставил программу на паузу — новые тренировки пока '
                    'не откроются.',
                PersonalProgram.Status.CLOSED:
                    'закрыл доступ к программе.',
                PersonalProgram.Status.ACTIVE:
                    'снова открыл программу.',
            }[personal.status]
            transaction.on_commit(lambda: send_in_background(
                personal.client,
                f'🏋️ {name_of(personal.coach)} {told} «{program.title}»',
                ('Открыть программу', path_of(program))
                if personal.status != PersonalProgram.Status.CLOSED
                else None))
        return Response(detail(personal, request, today))


def patch_errors(data, today):
    """(errors, the new start or None, the new title or '')."""

    errors = {}
    if 'opens' in data and data['opens'] not in PersonalProgram.Opens.values:
        errors['opens'] = ['day или week.']
    if ('status' in data
            and data['status'] not in PersonalProgram.Status.values):
        errors['status'] = ['active, paused или closed.']
    start = None
    if 'starts_on' in data:
        start = parse_date(data['starts_on'], today)
        if start is None:
            errors['starts_on'] = [bad_start_message]
    title = str(data.get('title') or '').strip()[:120]
    if 'title' in data and not title:
        errors['title'] = ['Напишите название программы.']
    return errors, start, title


class CalendarView(APIView):
    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    @transaction.atomic
    @publishes_draft
    def post(self, request, slug):
        plan = get_object_or_404(led_by(request.user).select_for_update(),
                                 program__slug=slug)
        enrollment = enrollment_for(plan)
        if request.data.get('start') != enrollment.started_on.isoformat():
            return Response(
                {'detail': 'Старт изменился. Обновите календарь.'},
                status=409,
            )
        rows = {d.day: d for d in plan.program.days.select_for_update()}
        action = request.data.get('action')
        days = request.data.get('days')
        if action == 'load':
            return self._load(request, plan, days, rows)
        return self._schedule(request, plan, action, days, rows)

    def _load(self, request, plan, days, rows):
        if (not isinstance(days, list) or len(days) != 1
                or not isinstance(days[0], dict)
                or type(days[0].get('day')) is not int):
            return Response({'detail': 'Выберите занятие.'}, status=400)
        item = days[0]
        row = rows.get(item['day'])
        if (not row or row.pk != item.get('id')
                or row.base != item.get('original')
                or WorkoutLog.objects.filter(day=row).exists()):
            return Response(
                {'detail': 'Занятие изменено или выполнено. Обновите план.'},
                status=409,
            )
        base = item.get('base')
        numbers = r'[0-9]+(?:[.,][0-9]+)?'
        if (not isinstance(base, str) or not base.strip()
                or len(base) > len(row.base) + 32
                or re.split(numbers, base) != re.split(numbers, row.base)):
            return Response({'detail': 'Проверьте нагрузку.'}, status=400)
        row.base = base
        row.save(update_fields=['base'])
        return Response(detail(plan, request, local_today(request.user)))

    def _schedule(self, request, plan, action, days, rows):
        from programs.exercises import MAX_DAY

        if (action not in ('publish', 'move') or not isinstance(days, list)
                or not 1 <= len(days) <= MAX_DAY
                or any(not isinstance(d, dict) or type(d.get('day')) is not int
                       or not 1 <= d['day'] <= MAX_DAY for d in days)):
            return Response({'detail': 'Проверьте выбранные дни.'}, status=400)
        targets = {d['day'] for d in days}
        moving = set()
        if action == 'move':
            for d in days:
                source = d.get('source')
                if (
                    type(source) is not int
                    or source not in rows
                    or rows[source].pk != d.get('id')
                    or source in moving
                ):
                    return Response(
                        {'detail': 'План изменился. Обновите календарь.'},
                        status=409,
                    )
                moving.add(source)
            if WorkoutLog.objects.filter(
                day_id__in=[rows[n].pk for n in moving]
            ).exists():
                return Response(
                    {'detail': 'Выполненные занятия нельзя переносить.'},
                    status=409,
                )
        if len(targets) != len(days) or targets & (set(rows) - moving):
            return Response(
                {'detail': 'Дата занята. Выберите другую дату.'}, status=409
            )
        return self._apply(request, plan, days, moving, rows)

    def _apply(self, request, plan, days, moving, rows):
        from programs.admin_api import ImportDaySerializer
        from programs.exercises import MAX_DAY

        if moving:
            ProgramDay.objects.filter(
                pk__in=[rows[n].pk for n in moving]
            ).update(day=F('day') + 2 * MAX_DAY)
            for d in days:
                row = rows[d['source']]
                row.day = d['day']
                row.save(update_fields=['day'])
        else:
            serializer = ImportDaySerializer(data=days, many=True)
            serializer.is_valid(raise_exception=True)
            if any(
                not d.get('base') or not d.get('title')
                for d in serializer.validated_data
            ):
                return Response(
                    {'detail': 'Нужны название и задание.'}, status=400
                )
            serializer.save(program=plan.program)
        return Response(detail(plan, request, local_today(request.user)))


class ShiftPersonalView(APIView):
    """POST /api/coach/personal/<slug>/shift/ {"from": "2026-12-21",
    "days": 7} — the workouts from that date on move by so many days (an
    illness, a trip; a minus — earlier). The ones the client has done stay
    where they are, and so does everything before the date: the coach may
    write something into the gap, then the client is back on the plan.
    The diary and the talk go along with their workouts."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def post(self, request, slug):
        from programs.exercises import MAX_DAY

        personal = get_object_or_404(led_by(request.user),
                                     program__slug=slug)
        today = local_today(request.user)
        try:
            since = date.fromisoformat(str(request.data.get('from')))
            shift = int(request.data.get('days'))
        except (TypeError, ValueError):
            since, shift = None, 0
        if since is None or not shift or abs(shift) > MAX_DAY:
            return self.refuse(bad_shift_message)

        program = personal.program
        enrollment = enrollment_for(personal)
        done = set(WorkoutLog.objects.filter(
            user=personal.client, day__program=program,
        ).values_list('day_id', flat=True))
        first = day_number(enrollment, since)
        with transaction.atomic():
            days = list(program.days.select_for_update().order_by('day'))
            moved = [d for d in days if d.day >= first and d.pk not in done]
            if not moved:
                return self.refuse(nothing_to_shift_message)
            if moved[0].day + shift < 1:
                return self.refuse(shift_start_message)
            if moved[-1].day + shift > MAX_DAY:
                return self.refuse(shift_far_message)
            ids = {d.pk for d in moved}
            taken = {d.day for d in days if d.pk not in ids}
            clash = sorted(taken & {d.day + shift for d in moved})
            if clash:
                dates = ', '.join(f'{day_date(enrollment, n):%d-%m-%Y}'
                                  for n in clash[:3])
                return self.refuse(
                    f'Не получится: на {dates} уже стоит другая тренировка. '
                    'Выберите другой срок.')
            # A day's number is unique in the program and checked row by
            # row: first out of the way, then to their places.
            rows = ProgramDay.objects.filter(pk__in=ids)
            rows.update(day=F('day') + 2 * MAX_DAY)
            rows.update(day=F('day') - 2 * MAX_DAY + shift)

        old = day_date(enrollment, moved[0].day)
        new = old + timedelta(days=shift)
        if personal.status != PersonalProgram.Status.CLOSED:
            transaction.on_commit(lambda: send_in_background(
                personal.client,
                f'🗓 План «{program.title}» сдвинут. Тренировка с '
                f'{old:%d-%m-%Y} теперь стоит на {new:%d-%m-%Y}, '
                'остальные — следом за ней.',
                ('Открыть программу', path_of(program))))
        data = detail(get_object_or_404(led_by(request.user),
                                        program__slug=slug), request, today)
        data['moved'] = len(moved)
        return Response(data)

    @staticmethod
    def refuse(message):
        return Response({'detail': message},
                        status=status.HTTP_400_BAD_REQUEST)


@transaction.atomic
def save_reply(request, personal, row, thread, text):
    author = request.user
    token = request.data.get('message_id', '')
    if not isinstance(token, str) or len(token) > 64:
        return Response(status=400), False
    if author.pk not in (personal.client_id, personal.coach_id):
        return Response(status=403), False
    log = WorkoutLog.objects.select_for_update().filter(
        user=personal.client, day=row).first()
    if not log or not any(x['thread'] == thread and x['question']
                          for x in log.exercises):
        return Response(status=400), False
    messages = WorkoutComment.objects.filter(day=row, thread=thread)
    if author.pk == personal.client_id and not messages.filter(
            author=personal.coach).exists():
        return Response(status=403), False
    return messages.get_or_create(
        day=row, author=author, thread=thread, message_id=token,
        defaults={'text': text})


def comment_data(comment, viewer):
    return {
        'id': comment.pk,
        'text': comment.text,
        'thread': comment.thread,
        'created_at': comment.created_at,
        'mine': comment.author_id == viewer.pk,
        'author': name_of(comment.author),
        'role': 'coach' if comment.author.is_coach or comment.author.is_admin
        else 'client',
    }


class WorkoutCommentsView(APIView):
    """GET /api/programs/<slug>/days/<day>/comments/ — the talk under a
    workout of a personal program (opening it marks the other side's
    comments read). POST {"text"} — a new one; the other side hears it in
    the bot. The client — on an open day; the coach — on any."""

    permission_classes = (IsAuthenticated,)

    def find(self, request, slug, day):
        program = get_object_or_404(TrainingProgram, slug=slug)
        personal = personal_of(program)
        if personal is None:
            return Response({'detail': not_personal_message},
                            status=status.HTTP_404_NOT_FOUND)
        row = get_object_or_404(ProgramDay, program=program, day=day)
        user = request.user
        if user.pk == personal.coach_id or user.is_admin:
            return personal, row
        if user.pk != personal.client_id:
            return Response({'detail': not_yours_message},
                            status=status.HTTP_403_FORBIDDEN)
        enrollment = enrollment_for(personal)
        state = day_state(day, enrollment, local_today(user))
        if state != 'open':
            from programs.views import STATE_MESSAGES

            return Response({'detail': STATE_MESSAGES[state],
                             'state': state},
                            status=status.HTTP_403_FORBIDDEN)
        return personal, row

    def get(self, request, slug, day):
        found = self.find(request, slug, day)
        if isinstance(found, Response):
            return found
        _, row = found
        comments = list(row.comments.select_related('author'))
        WorkoutComment.objects.filter(
            day=row, read_at__isnull=True,
        ).exclude(author=request.user).update(read_at=timezone.now())
        return Response([comment_data(c, request.user) for c in comments])

    def post(self, request, slug, day):
        found = self.find(request, slug, day)
        if isinstance(found, Response):
            return found
        personal, row = found
        text = str(request.data.get('text') or '').strip()[:2000]
        if not text:
            return Response({'text': [empty_message]},
                            status=status.HTTP_400_BAD_REQUEST)
        thread = request.data.get('thread')
        if thread:
            comment, created = save_reply(request, personal, row, thread, text)
            if isinstance(comment, Response):
                return comment
            if not created:
                return Response(comment_data(comment, request.user))
        elif request.data.get('message_id'):
            token = request.data['message_id']
            if not isinstance(token, str) or len(token) > 64:
                return Response(status=400)
            with transaction.atomic():
                ProgramDay.objects.select_for_update().get(pk=row.pk)
                comment, created = WorkoutComment.objects.get_or_create(
                    day=row, author=request.user, thread='', message_id=token,
                    defaults={'text': text})
            if not created:
                return Response(comment_data(comment, request.user))
        else:
            comment = WorkoutComment.objects.create(
                day=row, author=request.user, text=text)
        program = personal.program
        short = text if len(text) <= 300 else text[:300] + '…'
        if request.user.pk == personal.client_id:
            to, button = personal.coach, ('Ответить',
                                          coach_path(program))
        else:
            to, button = personal.client, ('Ответить',
                                           path_of(program, row.day))
        transaction.on_commit(lambda: send_in_background(
            to,
            f'💬 {name_of(request.user)} · день {row.day}, '
            f'{row.title}:\n{short}',
            button))
        return Response(comment_data(comment, request.user),
                        status=status.HTTP_201_CREATED)


def alert_personal_gaps(today=None):
    """Cron: the coach's nudge, once a day, when a running personal program
    has fewer than ALERT_DAYS written workouts ahead."""

    today = today or timezone.localdate()
    sent = 0
    for personal in (PersonalProgram.objects
                     .select_related('program', 'program__schedule', 'client')
                     .filter(status=PersonalProgram.Status.ACTIVE)):
        if personal.expired(today):
            continue
        schedule = personal.program.schedule
        if schedule.gap_alerted_on == today:
            continue
        enrollment = enrollment_for(personal)
        if day_number(enrollment, today) < -ALERT_DAYS:
            continue  # starts later on
        last = personal.program.days.aggregate(last=Max('day'))['last']
        until = day_date(enrollment, last) if last else None
        if until is not None and until >= today + timedelta(days=ALERT_DAYS):
            continue
        client = name_of(personal.client)
        text = (f'✍️ {client}: тренировки расписаны до {until:%d.%m}.'
                if until else f'✍️ {client}: в программе ещё нет тренировок.')
        text += ' Допишите следующий блок, чтобы клиенту было что открыть.'
        if not send_in_background(personal.coach, text,
                                  ('Открыть программу',
                                   coach_path(personal.program)), wait=True):
            continue
        schedule.gap_alerted_on = today
        schedule.save(update_fields=['gap_alerted_on'])
        sent += 1
    return sent


def alert_personal_terms():
    sent = 0
    rows = PersonalProgram.objects.filter(
        status='active', access_until__isnull=False,
        reminder_days__isnull=False).select_related('client', 'program')
    for row in rows:
        today = local_today(row.client)
        end = row.access_until
        if (row.reminded_until == end
                or not 0 <= (end - today).days <= row.reminder_days
                or today < enrollment_for(row).started_on):
            continue
        claimed = PersonalProgram.objects.filter(
            pk=row.pk, status='active', access_until=end,
            reminder_days=row.reminder_days, reminded_until__isnull=True)
        if not claimed.update(reminded_until=end):
            continue
        ok = False
        try:
            ok = send_in_background(
                row.client,
                f'Срок программы «{row.program.title}» до {end:%d.%m.%Y} '
                'включительно. Для продления свяжитесь с тренером.',
                ('Открыть программу', path_of(row.program)), wait=True)
        finally:
            if not ok:
                rows.model.objects.filter(
                    pk=row.pk, reminded_until=end).update(reminded_until=None)
        sent += int(bool(ok))
    return sent
