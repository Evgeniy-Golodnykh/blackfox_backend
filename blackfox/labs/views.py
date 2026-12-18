from django.contrib.auth import get_user_model
from rest_framework import status as http
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from coaching.access import can_view

from . import nudges, reading, services
from .models import LabReport

User = get_user_model()


def whose(request):
    """The user a request is about: `?user=<username>` for their coach or
    an admin, else the viewer; None when not allowed."""

    username = request.query_params.get('user') or request.user.username
    user = User.objects.filter(username=username).first()
    if user is None or not can_view(request.user, user):
        return None
    return user


def overview_of(request, user):
    data = services.overview(user)
    data['own'] = user.pk == request.user.pk
    data['can_ask'] = (user.pk != request.user.pk
                       and (request.user.is_coach or request.user.is_admin))
    return data


class LabsView(APIView):
    """GET /api/labs/?user= — the overview; POST — save a checked form."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        user = whose(request)
        if user is None:
            return Response({'detail': 'Нет доступа.'},
                            status=http.HTTP_404_NOT_FOUND)
        return Response(overview_of(request, user))

    def post(self, request):
        if request.user.role != User.Roles.USER:
            return Response({'detail': 'Анализы загружает клиент.'},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            report = services.save(request.user, request.data)
        except services.BadForm as error:
            return Response({'detail': str(error)},
                            status=http.HTTP_400_BAD_REQUEST)
        data = overview_of(request, request.user)
        data['saved'] = report.id
        return Response(data, status=http.HTTP_201_CREATED)


class ReadView(APIView):
    """POST /api/labs/read/ — a PDF or a photo in `file`; `consent=1` lets
    the AI read it. 409 {needs_consent} when only the AI can. Nothing is
    stored: the rows come back for the client to check."""

    permission_classes = (IsAuthenticated,)

    def post(self, request):
        upload = request.FILES.get('file')
        if upload is None:
            return Response({'detail': 'Выберите файл.'},
                            status=http.HTTP_400_BAD_REQUEST)
        consent = str(request.data.get('consent') or '') in ('1', 'true')
        try:
            data = reading.read(request.user, upload, consent)
        except reading.ConsentNeededError:
            return Response({'needs_consent': True,
                             'detail': 'Этот файл прочитает только ИИ.'},
                            status=http.HTTP_409_CONFLICT)
        except reading.ReadError as error:
            return Response({'detail': str(error)},
                            status=http.HTTP_400_BAD_REQUEST)
        return Response(data)


class ReportView(APIView):
    """DELETE /api/labs/<id>/ — the client removes a form."""

    permission_classes = (IsAuthenticated,)

    def delete(self, request, pk):
        deleted, _ = LabReport.objects.filter(pk=pk,
                                              user=request.user).delete()
        if not deleted:
            return Response(status=http.HTTP_404_NOT_FOUND)
        return Response(overview_of(request, request.user))


class MarkerView(APIView):
    """GET /api/labs/markers/<key>/?user= — one marker's history."""

    permission_classes = (IsAuthenticated,)

    def get(self, request, key):
        user = whose(request)
        data = services.marker_detail(user, key) if user else None
        if data is None:
            return Response({'detail': 'Нет такого показателя.'},
                            status=http.HTTP_404_NOT_FOUND)
        return Response(data)


class NudgeView(APIView):
    """GET /api/labs/nudge/ — the card for «Сегодня» or null;
    POST {id} — closed."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        return Response({'card': nudges.current(request.user)})

    def post(self, request):
        try:
            pk = int(request.data.get('id'))
        except (TypeError, ValueError):
            return Response(status=http.HTTP_400_BAD_REQUEST)
        nudges.dismiss(request.user, pk)
        return Response({'card': None})


class AskView(APIView):
    """POST /api/labs/ask/ {user, note} — a coach asks a client for labs."""

    permission_classes = (IsAuthenticated,)

    def post(self, request):
        viewer = request.user
        client = User.objects.filter(
            username=request.data.get('user') or '').first()
        if (client is None or client.pk == viewer.pk
                or not (viewer.is_coach or viewer.is_admin)
                or not can_view(viewer, client)):
            return Response({'detail': 'Нет доступа.'},
                            status=http.HTTP_404_NOT_FOUND)
        nudges.ask(viewer, client, request.data.get('note'))
        return Response({'asked': True})
