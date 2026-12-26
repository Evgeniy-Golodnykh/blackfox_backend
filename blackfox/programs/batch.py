"""One independent program day per selected personal calendar."""


from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import IsAdminOrCoach
from course.progress import local_today
from programs.access import day_date, day_number, day_state
from programs.admin_api import ImportDaySerializer
from programs.exercises import MAX_DAY
from programs.models import (
    CoachBatch, OwnWorkout, PersonalProgram, ProgramDay, ProgramEnrollment,
    WorkoutComment, WorkoutLog, WorkoutSkip,
)
from programs.personal import path_of, send_in_background


class Target(serializers.Serializer):
    slug = serializers.SlugField(max_length=150)
    date = serializers.DateField()


class Assignment(serializers.Serializer):
    targets = serializers.ListField(child=Target(), min_length=1,
                                    max_length=100)
    token = serializers.SlugField(max_length=80, required=False)
    workout = serializers.DictField(required=False)
    notify = serializers.BooleanField(default=False)

    def validate_targets(self, targets):
        if len(set(t['slug'] for t in targets)) != len(targets):
            raise serializers.ValidationError('Повтор клиента.')
        return targets


def reason(plan, number, date, today, occupied):
    if plan.status != 'active' or not plan.client.is_active:
        return 'Нет активного доступа'
    if number < 1:
        return 'До старта программы'
    if number > MAX_DAY or plan.expired(date):
        return 'После окончания программы'
    if date < today:
        return 'Дата прошла'
    if occupied:
        return 'Дата занята'
    return ''


def other_calendar_dates(plans, targets):
    # Expose only occupancy, never another program's workout or title.
    dates = {plans[t['slug']].client_id: t['date'] for t in targets}
    other = ProgramEnrollment.objects.filter(
        user_id__in=dates, left_on=None
    ).exclude(program_id__in=[p.program_id for p in plans.values()])
    candidates = {}
    for e in other.select_related('program', 'program__schedule',
                                  'program__personal'):
        date = dates[e.user_id]
        number = day_number(e, date)
        if day_state(number, e, date) == 'open':
            candidates.setdefault((e.program_id, number), []).append(
                (e.user_id, date))
    days = ProgramDay.objects.filter(
        program_id__in={key[0] for key in candidates},
        day__in={key[1] for key in candidates}
    ).values_list('program_id', 'day')
    return {entry for key in days for entry in candidates.get(key, [])}


def check(user, targets):
    slugs = [t['slug'] for t in targets]
    plans = {p.program.slug: p for p in PersonalProgram.objects.filter(
        coach=user, program__slug__in=slugs
    ).select_related('program', 'client').order_by('pk').select_for_update()}
    if len({p.client_id for p in plans.values()}) != len(slugs):
        raise serializers.ValidationError({'detail': 'Проверьте клиентов.'})
    ids = [p.program_id for p in plans.values()]
    starts = {(e.program_id, e.user_id): e.started_on for e in
              ProgramEnrollment.objects.select_for_update().filter(
                  program_id__in=ids, left_on=None)}
    taken = set(ProgramDay.objects.filter(program_id__in=ids).values_list(
        'program_id', 'day'))
    own = set(OwnWorkout.objects.filter(
        user_id__in=[p.client_id for p in plans.values()],
        done_on__in=[t['date'] for t in targets]
    ).values_list('user_id', 'done_on'))
    own.update(other_calendar_dates(plans, targets))
    result = []
    today = local_today(user)
    for t in targets:
        p = plans[t['slug']]
        start = starts.get((p.program_id, p.client_id))
        number = (t['date'] - start).days + 1 if start else 0
        busy = ((p.program_id, number) in taken
                or (p.client_id, t['date']) in own)
        result.append(dict(slug=t['slug'], day=number,
                           date=t['date'].isoformat(),
                           error=reason(p, number, t['date'], today, busy)))
    return plans, result


def receipt(batch):
    return dict(id=batch.pk, title=batch.workout['title'],
                targets=batch.targets, cancelled=batch.cancelled)


def notify_client(plan, date, title):
    send_in_background(
        plan.client, f'Новая тренировка на {date}: {title}',
        ('Открыть программу', path_of(plan.program)))


def publish(user, data):
    token = data.get('token')
    plans, rows = check(user, data['targets'])
    if not token:
        return Response({'targets': rows})
    if not isinstance(data.get('workout', {}).get('base'), str):
        raise serializers.ValidationError({'detail': 'Введите задание.'})
    serializer = ImportDaySerializer(
        data={**data.get('workout', {}), 'day': 1})
    serializer.is_valid(raise_exception=True)
    workout = dict(serializer.validated_data)
    workout.pop('day')
    for key in ('easy', 'hard', 'minutes', 'effort'):
        workout.setdefault(key, '' if key in ('easy', 'hard') else None)
    old = CoachBatch.objects.filter(owner=user, token=token).first()
    if old:
        expected = [(t['slug'], t['date']) for t in old.targets]
        if (expected != [(t['slug'], t['date']) for t in rows]
                or old.workout != workout):
            return Response({'detail': 'Повторите проверку.'}, status=409)
        return Response(receipt(old))
    if any(t['error'] for t in rows):
        return Response({'detail': 'Календарь изменился. Проверьте даты.'},
                        status=409)
    for row in rows:
        p = plans[row['slug']]
        day = ProgramDay.objects.create(
            program=p.program, day=row['day'], **workout)
        row['id'] = day.pk
        if data['notify']:
            transaction.on_commit(
                lambda plan=p, date=row['date']: notify_client(
                    plan, date, workout['title']))
    batch = CoachBatch.objects.create(
        owner=user, token=token, workout=workout, targets=rows)
    return Response(receipt(batch), status=201)


def can_remove(day, row, workout):
    if not day or day.day != row['day']:
        return False
    if day.program.slug != row['slug']:
        return False
    enrollment = ProgramEnrollment.objects.filter(
        program=day.program, user=day.program.personal.client).first()
    if (not enrollment
            or day_date(enrollment, day.day).isoformat() != row['date']):
        return False
    if not all(getattr(day, key) == value for key, value in workout.items()):
        return False
    return not any(model.objects.filter(day=day).exists()
                   for model in (WorkoutLog, WorkoutSkip, WorkoutComment))


class BatchView(APIView):
    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get(self, request):
        if request.query_params.get('source') == 'days':
            days = ProgramDay.objects.filter(
                program__personal__coach=request.user
            ).order_by('-pk').values(
                'id', 'title', 'base', 'easy', 'hard', 'minutes', 'effort')
            return Response(list(days[:100]))
        batches = CoachBatch.objects.filter(
            owner=request.user, cancelled=False).order_by('-pk')[:20]
        return Response([receipt(b) for b in batches])

    def post(self, request):
        form = Assignment(data=request.data)
        form.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                return publish(request.user, form.validated_data)
        except IntegrityError:
            return Response({'detail': 'Повторите проверку календарей.'},
                            status=409)


class CancelBatchView(APIView):
    permission_classes = BatchView.permission_classes

    @transaction.atomic
    def post(self, request, pk):
        batch = get_object_or_404(CoachBatch.objects.select_for_update(),
                                  pk=pk, owner=request.user)
        if batch.cancelled:
            return Response(receipt(batch))
        days = {d.pk: d for d in ProgramDay.objects.filter(
            pk__in=[t['id'] for t in batch.targets],
            program__personal__coach=request.user
        ).select_related('program').order_by('pk').select_for_update()}
        for row in batch.targets:
            day = days.get(row['id'])
            row['removed'] = can_remove(day, row, batch.workout)
            if row['removed']:
                day.delete()
        batch.cancelled = True
        batch.save(update_fields=['cancelled', 'targets'])
        return Response(receipt(batch))
