import json

from django.db import transaction
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from programs.models import (ProgramDay, ProgramEnrollment, WorkoutDraft,
                             WorkoutLog)


def check_owner(request):
    if request.query_params.get('owner', str(request.user.pk)) != str(
            request.user.pk):
        raise PermissionDenied()


def snapshot(user, row):
    draft = WorkoutDraft.objects.filter(owner=user, day=row).first()
    return dict(revision=draft.revision if draft else 0,
                data=draft.data if draft else None)


def close_draft(user, row):
    # Keep a version fence even if completion beat the first autosave.
    draft, _ = WorkoutDraft.objects.get_or_create(owner=user, day=row)
    draft.data = None
    draft.revision += 1
    draft.save()


def validate(value):
    if (not isinstance(value, dict)
            or not isinstance(value.get('rows'), list)
            or len(json.dumps(value, ensure_ascii=False)) > 500000):
        raise ValidationError('Проверьте черновик.')
    for item in value['rows']:
        if (not isinstance(item, dict)
                or not isinstance(item.get('key'), str)
                or not isinstance(item.get('sets'), list)):
            raise ValidationError('Проверьте подходы.')


class WorkoutDraftView(APIView):
    permission_classes = (IsAuthenticated,)

    @transaction.atomic
    def put(self, request, slug, day):
        from programs.views import open_day, plan_version
        check_owner(request)
        found = open_day(request, slug, day, writing=True)
        if isinstance(found, Response):
            return found
        enrollment, row, _ = found
        ProgramEnrollment.objects.select_for_update().get(pk=enrollment.pk)
        row = ProgramDay.objects.select_for_update().get(pk=row.pk)
        value = request.data.get('data')
        validate(value)
        draft, _ = WorkoutDraft.objects.get_or_create(
            owner=request.user, day=row)
        log = WorkoutLog.objects.filter(user=request.user, day=row).first()
        version = log.updated_at.isoformat() if log else None
        if (value.get('version') != version
                or value.get('planVersion') != plan_version(row)):
            return Response({'detail': 'Программа или результат изменились'},
                            status=409)
        if draft.data == value:
            return Response({'revision': draft.revision})
        if draft.revision != request.data.get('revision'):
            return Response({'detail': 'Черновик уже изменён'}, status=409)
        draft.data = value
        draft.revision += 1
        draft.save()
        return Response({'revision': draft.revision})

    @transaction.atomic
    def delete(self, request, slug, day):
        from programs.views import open_day
        check_owner(request)
        found = open_day(request, slug, day, writing=True)
        if isinstance(found, Response):
            return found
        enrollment, row, _ = found
        ProgramEnrollment.objects.select_for_update().get(pk=enrollment.pk)
        rev = snapshot(request.user, row)['revision']
        if str(rev) != request.query_params.get('revision'):
            return Response({'detail': 'Черновик уже изменён'}, status=409)
        close_draft(request.user, row)
        return Response(status=204)
