from programs import workout_drafts
import hashlib
import json
from datetime import date, timedelta

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from programs.execution import ExerciseResult
from course.progress import local_today
from programs.access import (
    TRIAL_DAYS, current_day, day_date, day_state, ends_on, first_day,
    has_paid, info_of, is_calendar, is_free, is_once, origin,
    personal_of, trial_end,
    trial_left, weeks_of,
)
from programs.models import (
    ProgramDay, ProgramEnrollment, TrainingProgram, WorkoutLog, WorkoutSkip,
)
from programs.preview import staff_overview, teaser
from programs.staff import can_manage

not_started_message = 'Программа ещё не начата.'
not_open_message = 'Эта программа скоро откроется.'
preview_message = ('Это просмотр программы. Отмечать тренировки можно, '
                   'когда начнёте её сами.')
START_AHEAD_DAYS = 120
bad_start_message = (f'Выберите дату старта — от сегодня и не позже чем '
                     f'через {START_AHEAD_DAYS} дней.')
started_message = ('Перенести старт можно, пока в дневнике нет ни одной '
                   'тренировки.')
personal_leave_message = ('Персональную программу ведёт тренер — '
                          'напишите ему, если хотите её остановить.')
STATE_MESSAGES = {
    'later': 'Эта тренировка откроется в свой день.',
    'before': 'Эта тренировка была до того, как вы подключились.',
    'paywall': 'Бесплатная неделя закончилась — оформите подписку, '
               'чтобы продолжить.',
    'paused': 'Тренер поставил программу на паузу.',
    'closed': 'Тренер закрыл доступ к программе.',
}


def plan_version(row):
    body = json.dumps([row.pk, row.easy, row.base, row.hard])
    return hashlib.sha256(body.encode()).hexdigest()


def log_data(log):
    if log is None:
        return None
    return {
        'version': log.updated_at.isoformat(),
        'level': log.level,
        'done_on': log.done_on,
        'result': log.result,
        'exercises': log.exercises,
        'feel': log.feel,
        'note': log.note,
        'effort': log.effort,
        'actual_minutes': log.actual_minutes,
    }


def overview(enrollment, today):
    program = enrollment.program
    first = first_day(enrollment)
    days = [d for d in program.days.all() if d.day >= first]
    logs = {log.day_id: log for log in WorkoutLog.objects.filter(
        user=enrollment.user, day__program=program)}
    now = current_day(enrollment, today)
    today_row = next((d for d in days if d.day == now), None)
    upcoming = next((d for d in days if d.day > now), None)
    once = is_once(program)
    return {
        'program': program.slug,
        'is_group': program.is_group,
        'title': program.title,
        'mode': 'calendar' if is_calendar(program) else 'personal',
        # once — a plan of a fixed length bought once; it ends on `ends_on`.
        'kind': 'once' if once else 'subscription',
        'weeks': weeks_of(program),
        'ends_on': ends_on(enrollment),
        # A one-off program's start can move while the diary is empty.
        'can_reschedule': once and not logs,
        # The date of day 1 (the program's for a calendar one).
        'starts_on': origin(enrollment),
        'started_on': enrollment.started_on,
        'current_day': now,
        'trial_days': TRIAL_DAYS,
        'trial_ends_on': trial_end(enrollment),
        'trial_left': trial_left(enrollment, today),
        'paid': has_paid(enrollment, today),
        'paid_until': enrollment.paid_until,
        # Price 0 ₽: open in full, nothing to pay (`paid` is true too).
        'free': is_free(program),
        'total_days': days[-1].day if days else 0,
        # None — a rest day (or nothing written yet, or not started yet).
        'today': (None if today_row is None else {
            'day': today_row.day,
            'title': today_row.title,
            'state': day_state(today_row.day, enrollment, today),
            'done': today_row.pk in logs,
        }),
        'next_day': upcoming.day if upcoming else None,
        'next_date': day_date(enrollment, upcoming.day) if upcoming else None,
        'days': [{
            'day': d.day,
            'date': day_date(enrollment, d.day),
            'title': d.title,
            'state': ('open' if d.pk in logs and personal_of(program)
                      and personal_of(program).expired(today)
                      and personal_of(program).status != 'closed'
                      else day_state(d.day, enrollment, today)),
            'done': d.pk in logs,
            'level': logs[d.pk].level if d.pk in logs else None,
        } for d in days],
        'done_count': len([d for d in days if d.pk in logs]),
        'personal': personal_data(enrollment),
    }


def personal_data(enrollment):
    """A coach's program for this client: who leads it, how it opens and
    the coach's comments not read yet. None for the shop's programs."""

    from programs.models import WorkoutComment
    from programs.personal import name_of

    personal = personal_of(enrollment.program)
    if personal is None:
        return None
    return {
        **personal.term(),
        'coach': name_of(personal.coach),
        'opens': personal.opens,
        'status': personal.status,
        'unread': WorkoutComment.objects.filter(
            day__program=enrollment.program, read_at__isnull=True,
        ).exclude(author=enrollment.user).count(),
    }


def enrollment_of(user, slug):
    """The client's place in the program — None if they never started it
    or left it (see `left_enrollment`)."""

    return (ProgramEnrollment.objects
            .select_related('program', 'program__schedule',
                            'program__info', 'program__personal',
                            'program__personal__coach')
            .filter(user=user, program__slug=slug, left_on__isnull=True)
            .first())


def left_enrollment(user, slug):
    return ProgramEnrollment.objects.filter(
        user=user, program__slug=slug, left_on__isnull=False).first()


class MyProgramsView(APIView):
    """GET /api/programs/ — the programs the user has started."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        today = local_today(request.user)
        enrollments = (ProgramEnrollment.objects
                       .select_related('program', 'program__personal',
                                       'program__personal__coach')
                       .filter(user=request.user, left_on__isnull=True)
                       .exclude(program__personal__status='closed')
                       .order_by('-started_on'))
        # A coach's personal program first: it's the one being led.
        rows = [overview(e, today) for e in enrollments]
        rows.sort(key=lambda r: r['personal'] is None)
        return Response(rows)


class ProgramView(APIView):
    """GET /api/programs/<slug>/ — the user's progress in the program
    (404 if not started; `available` says whether it can be started)."""

    permission_classes = (IsAuthenticated,)

    def get(self, request, slug):
        today = local_today(request.user)
        program = TrainingProgram.objects.filter(slug=slug).first()
        if program is not None and can_manage(request.user, program):
            return Response(staff_overview(program, request.user, today))
        enrollment = enrollment_of(request.user, slug)
        if enrollment is None:
            available = bool(program and program.is_published)
            return Response({
                'detail': not_started_message,
                'available': available,
                # Left it: «Вернуться» brings it back as it was.
                'left': bool(program and not program.is_group
                             and left_enrollment(request.user, slug)),
                'preview_days': teaser(program, today) if available else [],
            }, status=status.HTTP_404_NOT_FOUND)
        return Response(overview(enrollment, today))


def chosen_start(data, today):
    """The date from {"starts_on"} (today if not given), or None if it
    isn't a date from today to START_AHEAD_DAYS ahead."""

    raw = data.get('starts_on')
    if not raw:
        return today
    try:
        chosen = date.fromisoformat(str(raw))
    except ValueError:
        return None
    if not today <= chosen <= today + timedelta(days=START_AHEAD_DAYS):
        return None
    return chosen


class StartProgramView(APIView):
    """POST /api/programs/<slug>/start/ — begin today with the free week.
    Starting again keeps the progress. A one-off program starts on the
    date the client picked ({"starts_on": "YYYY-MM-DD"}, today if not
    given); posting another date moves the start while the diary is
    empty."""

    permission_classes = (IsAuthenticated,)

    def post(self, request, slug):
        program = TrainingProgram.objects.filter(
            slug=slug, is_published=True, is_group=False).first()
        if program is None:
            return Response({'detail': not_open_message},
                            status=status.HTTP_404_NOT_FOUND)
        today = local_today(request.user)
        start = today
        if is_once(program):
            start = chosen_start(request.data, today)
            if start is None:
                return Response({'starts_on': [bad_start_message]},
                                status=status.HTTP_400_BAD_REQUEST)
        enrollment, created = ProgramEnrollment.objects.get_or_create(
            user=request.user, program=program,
            defaults={'started_on': start})
        if not created and enrollment.left_on is not None:
            # Back after leaving: the same start, diary and paid days —
            # no second free week.
            enrollment.left_on = None
            enrollment.save(update_fields=['left_on'])
        if created:
            from programs.bot import tell_authors

            transaction.on_commit(lambda: tell_authors(
                program, f'🆕 Новый участник в «{program.title}»: '
                f'{request.user.get_full_name() or request.user.username}.'))
        if (not created and is_once(program)
                and request.data.get('starts_on')
                and start != enrollment.started_on):
            if WorkoutLog.objects.filter(user=request.user,
                                         day__program=program).exists():
                return Response({'starts_on': [started_message]},
                                status=status.HTTP_400_BAD_REQUEST)
            enrollment.started_on = start
            enrollment.save(update_fields=['started_on'])
        return Response(overview(enrollment, today))


class LeaveProgramView(APIView):
    """POST /api/programs/<slug>/leave/ — the client stops the program: it
    leaves their calendar and the bot's messages. The diary and the paid
    days stay; starting again brings it back as it was. A coach's personal
    program is the coach's to close."""

    permission_classes = (IsAuthenticated,)

    def post(self, request, slug):
        enrollment = enrollment_of(request.user, slug)
        if enrollment is None:
            return Response({'detail': not_started_message},
                            status=status.HTTP_404_NOT_FOUND)
        if personal_of(enrollment.program) is not None:
            return Response({'detail': personal_leave_message},
                            status=status.HTTP_400_BAD_REQUEST)
        enrollment.left_on = local_today(request.user)
        enrollment.save(update_fields=['left_on'])
        return Response(status=status.HTTP_204_NO_CONTENT)


class LogSerializer(serializers.ModelSerializer):
    exercises = serializers.ListField(child=ExerciseResult(), required=False,
                                      max_length=100)

    def validate_exercises(self, rows):
        for key in ('key', 'thread'):
            if len({r[key] for r in rows}) != len(rows):
                raise serializers.ValidationError('Повтор упражнения')
        return rows

    class Meta:
        model = WorkoutLog
        fields = ('level', 'result', 'feel', 'note', 'effort',
                  'actual_minutes', 'exercises')


def open_day(request, slug, day, writing=False):
    """(enrollment, program day, today) or an error Response. Staff see
    any day; to write the diary they need the program started."""

    enrollment = enrollment_of(request.user, slug)
    program = TrainingProgram.objects.filter(slug=slug).first()
    if program is not None and can_manage(request.user, program):
        if writing and enrollment is None:
            return Response({'detail': preview_message},
                            status=status.HTTP_403_FORBIDDEN)
        row = get_object_or_404(ProgramDay, program=program, day=day)
        return enrollment, row, local_today(request.user)
    if enrollment is None:
        return Response({'detail': not_started_message},
                        status=status.HTTP_404_NOT_FOUND)
    row = get_object_or_404(ProgramDay, program=enrollment.program, day=day)
    today = local_today(request.user)
    state = day_state(day, enrollment, today)
    personal = personal_of(enrollment.program)
    if (not writing and personal and personal.status != 'closed'
            and personal.expired(today)
            and WorkoutLog.objects.filter(
                user=request.user, day=row).exists()):
        return enrollment, row, today
    if state != 'open':
        return Response({'detail': STATE_MESSAGES[state], 'state': state},
                        status=status.HTTP_403_FORBIDDEN)
    return enrollment, row, today


class ProgramDayView(APIView):
    """GET /api/programs/<slug>/days/<day>/ — an open workout: the three
    versions and the user's diary entry.
    PUT — write the diary entry; DELETE — remove it."""

    permission_classes = (IsAuthenticated,)

    def get(self, request, slug, day):
        found = open_day(request, slug, day)
        if isinstance(found, Response):
            return found
        enrollment, row, _ = found
        log = WorkoutLog.objects.filter(user=request.user, day=row).first()
        return Response(self.data(row, log, request.user))

    @transaction.atomic
    def put(self, request, slug, day):
        workout_drafts.check_owner(request)
        found = open_day(request, slug, day, writing=True)
        if isinstance(found, Response):
            return found
        enrollment, row, today = found
        ProgramEnrollment.objects.select_for_update().get(pk=enrollment.pk)
        log = WorkoutLog.objects.select_for_update().filter(
            user=request.user, day=row).first()
        row = ProgramDay.objects.select_for_update().get(pk=row.pk)
        if ('plan_version' in request.data
                and request.data['plan_version'] != plan_version(row)):
            return Response({'detail': 'Тренер обновил план',
                             'current': log_data(log)}, status=409)
        version = log.updated_at.isoformat() if log else None
        if request.data.get('version', version) != version:
            current = self.data(row, log, request.user)
            if log and all(k in ('version', 'plan_version') or (
                    k in current['log'] and current['log'][k] == v)
                    for k, v in request.data.items()):
                return Response(current)
            return Response({'detail': 'Дневник уже изменён',
                             'current': current['log']}, status=409)
        return self.write(request, row, log, enrollment, today)

    def write(self, request, row, log, enrollment, today):
        rev = request.query_params.get('draft_rev')
        if rev is not None and rev != str(
                workout_drafts.snapshot(request.user, row)['revision']):
            return Response({'detail': 'Черновик уже изменён',
                             'current': log_data(log)}, status=409)
        skips = WorkoutSkip.objects.filter(user=request.user, day=row)
        if 'skip_reason' in request.data:
            reason = request.data['skip_reason']
            if len(request.data) != 1 or WorkoutLog.objects.filter(
                    user=request.user, day=row).exists():
                raise serializers.ValidationError('Уже есть результат')
            if reason is None:
                skips.delete()
            else:
                if day_date(enrollment, row.day) > today:
                    raise serializers.ValidationError('День ещё не наступил')
                reason = serializers.CharField(max_length=160).run_validation(
                    reason)
                WorkoutSkip.objects.update_or_create(
                    user=request.user, day=row, defaults={'reason': reason})
            return Response(self.data(row, None, request.user))
        if not request.data and skips.exists():
            raise serializers.ValidationError('Укажите результат')
        skips.delete()
        serializer = LogSerializer(log, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            log, _ = WorkoutLog.objects.select_for_update().get_or_create(
                user=request.user, day=row, defaults={'done_on': today})
            serializer.instance = log
            log = serializer.save()
        workout_drafts.close_draft(request.user, row)
        return Response(self.data(row, log, request.user))

    def delete(self, request, slug, day):
        found = open_day(request, slug, day, writing=True)
        if isinstance(found, Response):
            return found
        WorkoutLog.objects.filter(user=request.user, day=found[1]).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @staticmethod
    def data(row, log, user):
        days = list(row.program.days.values_list('day', flat=True))
        later = [d for d in days if d > row.day]
        earlier = [d for d in days if d < row.day]
        personal = personal_of(row.program)
        entry = log_data(log)
        if log:
            from programs.import_whoop import linked_readings
            entry['sensors'] = linked_readings(
                user, 'log', [log.pk]).get(log.pk, [])
        return {
            'day': row.day,
            'title': row.title,
            # A personal program has one version (the base) and the talk
            # with the coach under it.
            'single': personal is not None,
            'comments': row.comments.count() if personal else 0,
            'minutes': row.minutes,
            'versions': {
                'easy': row.easy or row.base,
                'base': row.base,
                'hard': row.hard or row.base,
            },
            'draft': workout_drafts.snapshot(user, row),
            'plan_version': plan_version(row),
            'log': entry,
            'skip_reason': WorkoutSkip.objects.filter(
                user=user, day=row).values_list('reason', flat=True).first(),
            'prev_day': earlier[-1] if earlier else None,
            'next_day': later[0] if later else None,
        }


class DiaryView(APIView):
    """GET /api/programs/<slug>/diary/ — the user's entries, newest first."""

    permission_classes = (IsAuthenticated,)

    def get(self, request, slug):
        logs = (WorkoutLog.objects.select_related('day')
                .filter(user=request.user, day__program__slug=slug))
        from programs.import_whoop import linked_readings
        by_log = linked_readings(request.user, 'log', logs)
        return Response([{
            'day': log.day.day,
            'sensors': by_log.get(log.pk, []),
            'whoop': next((r for r in by_log.get(log.pk, [])
                           if r['source'] == 'whoop'), None),
            'title': log.day.title,
            **log_data(log),
        } for log in logs])


def card_data(program):
    """A program written in the app: what its shop card shows."""

    info = info_of(program)
    if info is None:
        return {}
    return {
        'title': program.title,
        'sport': info.sport,
        'kind': info.kind,
        'summary': info.summary,
        'weeks': info.weeks,
        'days_per_week': info.days_per_week,
        'minutes': info.minutes,
    }


def author_card(user, request):
    """The program's coach as the shop shows them: name, photo and the
    coach's public profile."""

    profile = getattr(user, 'coach_profile', None)
    full = ' '.join(p for p in (user.first_name, user.last_name) if p)
    return {
        'name': full or user.username,
        'image': (request.build_absolute_uri(user.image.url)
                  if user.image else None),
        'bio': profile.bio if profile else '',
        'specialization': profile.specialization if profile else [],
        'experience_years': profile.experience_years if profile else 0,
    }


class ProgramCatalogView(APIView):
    """GET /api/programs/catalog/ — what the shop shows from the server:
    each program's price and whether it can be started; for the programs
    written in the app (one-off ones) also their card."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        from programs.models import ProgramPrice

        prices = dict(ProgramPrice.objects.values_list('program__slug',
                                                       'rubles'))
        return Response([{
            'program': p.slug,
            'price': prices.get(p.slug),
            'is_published': p.is_published,
            'label': p.label.text if hasattr(p, 'label') else '',
            'photo': (request.build_absolute_uri(p.photo.image.url)
                      if hasattr(p, 'photo') else None),
            'authors': [author_card(a.user, request)
                        for a in p.authors.all()],
            **card_data(p),
        } for p in TrainingProgram.objects.filter(
            personal__isnull=True, is_group=False).select_related(
            'info', 'label', 'photo').prefetch_related(
                'authors__user__coach_profile')])
