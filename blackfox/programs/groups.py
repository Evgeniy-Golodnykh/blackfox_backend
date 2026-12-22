import secrets

from django.db import transaction
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import IsAdminOrCoach
from coaching.access import coached_ids
from course.progress import local_today
from programs.admin_api import ImportDaySerializer, User, program_data
from programs.models import (
    ProgramAuthor, ProgramEnrollment, ProgramSchedule, TrainingProgram,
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
