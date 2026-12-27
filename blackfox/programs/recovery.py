from datetime import timedelta

from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from checkins.models import DailyCheckin
from coaching.access import coach_of, target_user
from course.progress import local_today
from programs.fox_result import PreviewLimit
from programs.readiness_context import context, options_for
from programs.readiness import advice, available, readiness
from programs.load import monday
from programs.models import OwnWorkout, TrainingPhase, WorkoutLog
from training.models import FoodDiary


class Schedule(serializers.Serializer):
    start = serializers.DateField()
    phase = serializers.ChoiceField(
        choices=TrainingPhase.Kind.choices, allow_null=True, required=True)
    weeks = serializers.IntegerField(min_value=1, max_value=4)


def editable(viewer, user):
    return viewer.is_coach and viewer != user and coach_of(user) == viewer


def history(user, start, today):
    days = {start + timedelta(days=i): dict(count=0, measured=0, load=None)
            for i in range((today - start).days + 1)}
    filters = dict(user=user, done_on__range=(start, today))
    for logs, duration in (
        (WorkoutLog.objects.filter(**filters), 'actual_minutes'),
        (OwnWorkout.objects.filter(done=True, **filters), 'minutes'),
    ):
        for date, mins, effort in logs.values_list(
                'done_on', duration, 'effort'):
            row = days[date]
            row['count'] += 1
            if mins and effort:
                row['measured'] += 1
                row['load'] = (row['load'] or 0) + mins * effort
    entries = dict(user=user, date__range=(start, today))
    for check in DailyCheckin.objects.filter(**entries).values(
            'date', 'sleep', 'stress', 'wellbeing', 'hunger'):
        days[check.pop('date')].update(check)
    for food in FoodDiary.objects.filter(
            calories_actual__gt=0, **entries).values(
            'date', 'calories_actual', 'protein_actual',
            'calories_target', 'protein_target'):
        days[food.pop('date')].update(food)
    return [dict(date=date, **row) for date, row in days.items()]


class RecoveryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = target_user(request)
        today = local_today(user)
        first = monday(today) - timedelta(weeks=7)
        phases = TrainingPhase.objects.filter(
            user=user, start__range=(first, first + timedelta(weeks=15)))
        days = history(user, first - timedelta(days=28), today)
        schedule = {p.start.isoformat(): p.kind for p in phases}
        phase = schedule.get(monday(today).isoformat())
        fox = (user == request.user or editable(request.user, user))
        fox = fox and available(user)
        plans = options_for(user, today) if fox else []
        return Response(dict(
            plans=[dict(id=d.pk, title=d.title, date=date,
                        program=d.program.title) for date, _, d in plans],
            days=days, readiness=readiness(days, phase),
            fox=fox,
            phases=dict(TrainingPhase.Kind.choices),
            can_edit=editable(request.user, user),
            weeks=[dict(start=first + timedelta(weeks=i))
                   for i in range(16)],
            schedule=schedule,
        ))

    def get_throttles(self):
        if self.request.method == 'POST':
            return [PreviewLimit()]
        return super().get_throttles()

    def post(self, request):
        user = target_user(request)
        trainer = user != request.user
        if trainer and not editable(request.user, user):
            raise PermissionDenied()
        from aicoach.context import prefs_of
        from aicoach.facts import devices
        prefs = prefs_of(user)
        if not prefs.use_diary or not prefs.use_programs:
            raise PermissionDenied()
        today = local_today(user)
        phase = TrainingPhase.objects.filter(
            user=user, start=monday(today)).values_list(
                'kind', flat=True).first()
        days = history(user, today - timedelta(days=28), today)
        facts = readiness(days, phase)
        if not facts or not available(user):
            raise PermissionDenied()
        facts.update(context(user, today, days[:-1],
                             request.data.get('day')))
        facts['food_today_partial'] = {
            k: v for k, v in days[-1].items()
            if k.startswith(('calories_', 'protein_'))}
        if not trainer:
            readings = devices(user, today, today, prefs)
            if readings:
                facts['devices'] = readings
        slot = facts['plan'].pop('slot') if facts['plan'] else 0
        return Response(advice(user, facts, trainer, today, slot))

    def put(self, request):
        user = target_user(request)
        if not editable(request.user, user):
            raise PermissionDenied()
        form = Schedule(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        week = monday(local_today(user))
        dates = [data['start'] + timedelta(weeks=i)
                 for i in range(data['weeks'])]
        if (dates[0].weekday() or dates[0] < week - timedelta(weeks=7)
                or dates[-1] > week + timedelta(weeks=8)):
            raise serializers.ValidationError('Проверьте границы этапа')
        with transaction.atomic():
            if data['phase'] is None:
                TrainingPhase.objects.filter(
                    user=user, start__in=dates).delete()
            else:
                for start in dates:
                    TrainingPhase.objects.update_or_create(
                        user=user, start=start, defaults=dict(
                            kind=data['phase'], assigned_by=request.user))
        return self.get(request)
