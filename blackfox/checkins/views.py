from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from checkins.models import DailyCheckin, WeighIn
from checkins.serializers import CheckinSerializer, WeightSerializer
from coaching.access import can_view

User = get_user_model()

HISTORY_DAYS = 60

only_clients_message = 'Чек-ин отмечает только клиент.'
not_your_client_message = 'Это не ваш клиент.'
only_clients_photo_message = 'Фото прогресса добавляет только клиент.'


def can_read(viewer, username):
    user = User.objects.filter(username=username).first()
    return user is not None and can_view(viewer, user)


class CheckinsView(APIView):
    """GET /api/checkins/?user=<username> — last 60 days, newest first.
    POST /api/checkins/ — the client's own check-in for a day (upsert)."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        username = request.query_params.get('user') or request.user.username
        if not can_read(request.user, username):
            return Response({'detail': not_your_client_message},
                            status=status.HTTP_403_FORBIDDEN)
        since = timezone.localdate() - timedelta(days=HISTORY_DAYS)
        checkins = DailyCheckin.objects.filter(
            user__username=username, date__gte=since,
        ).select_related('user')
        return Response(CheckinSerializer(checkins, many=True).data)

    @transaction.atomic
    def post(self, request):
        if request.user.role != User.Roles.USER:
            return Response({'detail': only_clients_message},
                            status=status.HTTP_403_FORBIDDEN)
        serializer = CheckinSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        date = data.pop('date')
        User.objects.select_for_update().get(pk=request.user.pk)
        previous = WeighIn.objects.filter(user=request.user, date=date)
        if data.get('weight') is None:
            measured = previous.first()
            if measured:
                data['weight'] = measured.weight
        previous.delete()
        checkin, created = DailyCheckin.objects.update_or_create(
            user=request.user, date=date, defaults=data,
        )
        return Response(
            CheckinSerializer(checkin).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class ProgressPhotosView(APIView):
    """GET /api/progress-photos/?user=<username> — the months with photos
    (the client's own, or a coach's client).
    POST /api/progress-photos/ {pose, image} — this month's photo of the
    pose, the client's own; replaces the one taken before."""

    permission_classes = (IsAuthenticated,)
    parser_classes = (MultiPartParser, FormParser, JSONParser)

    def get(self, request):
        from checkins.photos import overview
        from course.progress import local_today

        username = request.query_params.get('user') or request.user.username
        user = User.objects.filter(username=username).first()
        if user is None or not can_view(request.user, user):
            return Response({'detail': not_your_client_message},
                            status=status.HTTP_403_FORBIDDEN)
        data = overview(user, local_today(user))
        data['own'] = user.pk == request.user.pk
        return Response(data)

    def post(self, request):
        from checkins.photos import BadPhoto, overview, save_photo
        from course.progress import local_today

        if request.user.role != User.Roles.USER:
            return Response({'detail': only_clients_photo_message},
                            status=status.HTTP_403_FORBIDDEN)
        upload = request.FILES.get('image')
        if upload is None:
            return Response({'detail': 'Нет фото.'},
                            status=status.HTTP_400_BAD_REQUEST)
        today = local_today(request.user)
        try:
            save_photo(request.user, request.data.get('pose'), upload, today)
        except BadPhoto as err:
            return Response({'detail': str(err)},
                            status=status.HTTP_400_BAD_REQUEST)
        data = overview(request.user, today)
        data['own'] = True
        return Response(data, status=status.HTTP_201_CREATED)


class ProgressPhotoView(APIView):
    """DELETE /api/progress-photos/<id>/ — the client removes their own."""

    permission_classes = (IsAuthenticated,)

    def delete(self, request, pk):
        from checkins.models import ProgressPhoto
        from checkins.photos import delete_photo

        photo = ProgressPhoto.objects.filter(pk=pk,
                                             user=request.user).first()
        if photo is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        delete_photo(photo)
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProgressPhotoImageView(APIView):
    """GET /api/progress-photos/<id>/image/?s=… — the JPEG, by the signed
    link the list gives (an <img> can't send the login token)."""

    permission_classes = (AllowAny,)
    authentication_classes = ()

    def get(self, request, pk):
        from django.http import FileResponse, Http404

        from checkins.photos import photo_from_link

        photo = photo_from_link(pk, request.query_params.get('s'))
        if photo is None:
            raise Http404
        try:
            response = FileResponse(photo.image.open('rb'),
                                    content_type='image/jpeg')
        except FileNotFoundError:
            raise Http404
        response['Cache-Control'] = 'private, max-age=3600'
        return response


class WeightsView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        username = request.query_params.get('user') or request.user.username
        if not can_read(request.user, username):
            return Response({'detail': not_your_client_message}, status=403)
        rows = WeighIn.objects.filter(user__username=username)
        # Include older measurements outside the 60-day check-in window.
        older = DailyCheckin.objects.filter(
            user__username=username, weight__isnull=False,
            date__lt=timezone.localdate() - timedelta(days=HISTORY_DAYS))
        return Response(WeightSerializer([*rows, *older], many=True).data)

    @transaction.atomic
    def post(self, request):
        if request.user.role != User.Roles.USER:
            return Response({'detail': only_clients_message}, status=403)
        serializer = WeightSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        User.objects.select_for_update().get(pk=request.user.pk)
        key = dict(user=request.user, date=data['date'])
        checkin = DailyCheckin.objects.filter(**key).first()
        if checkin:
            checkin.weight = data['weight']
            checkin.save(update_fields=['weight', 'updated_at'])
        else:
            WeighIn.objects.update_or_create(
                **key, defaults={'weight': data['weight']})
        return Response(serializer.data)
