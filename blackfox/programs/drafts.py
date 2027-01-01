"""Private editing state. Only the normal publish views can change a plan."""
import json
from functools import wraps

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from programs.models import ProgramDraft

CONFLICT = {'detail': 'Версия изменилась. Откройте свежий черновик.'}


def owned(request):
    user = request.user
    if not (user.is_coach or user.is_admin):
        raise PermissionDenied()
    return ProgramDraft.objects.filter(owner=user)


def info(row):
    data = row.data
    return dict(key=row.key, revision=row.revision, updated=row.updated,
                title=data['title'], count=data['count'], kind=data['kind'])


def validate(data):
    kinds = ('personal', 'group', 'subscription', 'once', 'day')
    if (not isinstance(data, dict) or data.get('kind') not in kinds
            or not isinstance(data.get('title'), str)
            or len(data['title']) > 200
            or not isinstance(data.get('count'), int)
            or not isinstance(data.get('plan'), dict)
            or len(json.dumps(data, ensure_ascii=False)) > 1000000):
        raise ValidationError('Проверьте содержимое и размер черновика.')


class DraftsView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        return Response([info(r) for r in owned(request).order_by('-updated')])


class DraftView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, key):
        row = get_object_or_404(owned(request), key=key)
        return Response({**info(row), 'data': row.data})

    @transaction.atomic
    def put(self, request, key):
        rows = owned(request)
        data = request.data.get('data')
        validate(data)
        version = request.data.get('revision')
        if len(key) > 64 or type(version) is not int:
            raise ValidationError('Неверная версия.')
        if version == 0:
            row, created = rows.get_or_create(
                owner=request.user, key=key, defaults={'data': data})
            if created:
                return Response(info(row), status=201)
        row = rows.select_for_update().filter(key=key).first()
        if row and row.data == data:
            return Response(info(row))
        if not row or row.revision != version:
            return Response(CONFLICT, status=409)
        row.revision += 1
        row.data = data
        row.save()
        return Response(info(row))

    def delete(self, request, key):
        revision = request.query_params.get('revision', '')
        if not revision.isdigit() or len(revision) > 10:
            raise ValidationError('Укажите версию.')
        deleted, _ = owned(request).filter(key=key, revision=revision).delete()
        if not deleted:
            return Response(CONFLICT, status=409)
        return Response(status=204)


def publishes_draft(method):
    @wraps(method)
    def publish(view, request, *args, **kwargs):
        key = request.query_params.get('draft_key')
        if not key:
            return method(view, request, *args, **kwargs)
        with transaction.atomic():
            row = owned(request).select_for_update().filter(key=key).first()
            if not row or str(row.revision) != request.query_params.get('rev'):
                return Response(CONFLICT, status=409)
            request.program_draft = row.data
            result = method(view, request, *args, **kwargs)
            if 200 <= result.status_code < 300:
                row.delete()
            return result
    return publish
