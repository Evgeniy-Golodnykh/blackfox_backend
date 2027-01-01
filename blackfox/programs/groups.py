from bisect import bisect_left
import secrets

from programs.drafts import publishes_draft
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import IsAdminOrCoach
from coaching.access import coached_ids
from course.progress import local_today
from programs.admin_api import (
    CanManageProgram, ImportDaySerializer, User, client_name, program_data,
)
from programs.models import (
    ProgramAuthor, ProgramEnrollment, ProgramSchedule, TrainingProgram,
    WorkoutLog,
)
from programs.personal import parse_date


def write_days(program, data, limit=731):
    days = ImportDaySerializer(data=data, many=True, allow_empty=False,
                               context={'program': program})
    days.is_valid(raise_exception=True)
    rows = days.validated_data
    if (len({r['day'] for r in rows}) != len(rows)
            or any(r['day'] < 1 or r['day'] > limit or not r.get('base')
                   or not r.get('title') for r in rows)):
        raise serializers.ValidationError('Проверьте дни и задания.')
    days.save(program=program)


def fill_catalog(program, data, coach):
    once = program.info.kind == 'once'
    if not once:
        start = serializers.DateField().run_validation(data.get('starts_on'))
        program.schedule.starts_on = start
        program.schedule.save(update_fields=['starts_on'])
    write_days(program, data['initial_days'],
               program.info.weeks * 7 if once else 731)
    if not coach and data.get('publish') is True:
        program.is_published = True
        program.save(update_fields=['is_published'])


class GroupView(APIView):
    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    @transaction.atomic
    @publishes_draft
    def post(self, request):
        from programs.staff import duties_of

        if not (duties_of(request.user) or {}).get('programs'):
            return Response({'detail': 'Нет доступа к программам.'},
                            status=403)
        data = request.data
        ids = serializers.ListField(
            child=serializers.IntegerField(min_value=1), min_length=2,
        ).run_validation(data.get('members'))
        users = User.objects.filter(pk__in=ids, role='user', is_active=True)
        if not request.user.is_admin:
            users = users.filter(pk__in=coached_ids(request.user))
        if users.count() != len(ids):
            raise serializers.ValidationError('Проверьте участников группы.')
        title = serializers.CharField(max_length=120).run_validation(
            data.get('title'))
        start = parse_date(data.get('starts_on'), local_today(request.user))
        if not start:
            raise serializers.ValidationError('Проверьте дату старта.')
        program = TrainingProgram.objects.create(
            title=title, slug='group-' + secrets.token_hex(8), is_group=True)
        ProgramAuthor.objects.create(program=program, user=request.user)
        ProgramSchedule.objects.create(
            program=program, mode='calendar', starts_on=start)
        write_days(program, data.get('initial_days'))
        ProgramEnrollment.objects.bulk_create([
            ProgramEnrollment(program=program, user_id=pk, started_on=start)
            for pk in ids
        ])
        return Response(program_data(program), status=201)


def roster(program, today):
    from programs.staff import clients_of

    start = program.schedule.starts_on
    last = (today - start).days + 1
    days = list(program.days.filter(day__lte=last).order_by('day')
                .values_list('day', flat=True))
    logs = {}
    for uid, day in WorkoutLog.objects.filter(
            day__program=program, day__day__lte=last,
            done_on__lte=today).values_list('user_id', 'day__day'):
        logs.setdefault(uid, []).append(day)
    result = []
    for row in clients_of(program).select_related('user').order_by('pk'):
        first = (row.started_on - start).days + 1
        done = sum(n >= first for n in logs.get(row.user_id, []))
        result.append(dict(id=row.user_id, name=client_name(row.user),
                           done=done, planned=len(days)
                           - bisect_left(days, first)))
    return result


class RosterView(APIView):
    permission_classes = (IsAuthenticated, CanManageProgram)

    def get(self, request, slug):
        group = get_object_or_404(TrainingProgram, slug=slug, is_group=True)
        return Response(roster(group, local_today(request.user)))

    @transaction.atomic
    def post(self, request, slug):
        group = get_object_or_404(TrainingProgram.objects.select_for_update(),
                                  slug=slug, is_group=True)
        today = local_today(request.user)
        uid = serializers.IntegerField(min_value=1).run_validation(
            request.data.get('user'))
        action = serializers.ChoiceField(['add', 'remove']).run_validation(
            request.data.get('action'))
        if action == 'remove':
            row = get_object_or_404(
                group.enrollments.select_for_update(), user_id=uid,
                left_on__isnull=True)
            row.left_on = today
            row.save(update_fields=['left_on'])
        else:
            self.add(request.user, group, uid, today)
        return Response(roster(group, today))

    @staticmethod
    def add(coach, group, uid, today):
        clients = User.objects.filter(role='user', is_active=True)
        if not coach.is_admin:
            clients = clients.filter(pk__in=coached_ids(coach))
        user = get_object_or_404(clients, pk=uid)
        start = max(today, group.schedule.starts_on)
        row, created = group.enrollments.select_for_update().get_or_create(
            user=user, defaults={'started_on': start})
        if not created and row.left_on:
            row.started_on = start
            row.left_on = None
            row.save(update_fields=['started_on', 'left_on'])
