from datetime import date

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from coaching.access import can_view
from recap.periods import is_open, latest, period_of, title
from recap.stats import MIN_LOGGED, logged_days, recap

User = get_user_model()

not_your_client_message = 'Это не ваш клиент.'
not_ready_message = 'Итогов за этот период пока нет.'


def viewed_user(request):
    username = request.query_params.get('user')
    if not username:
        return request.user
    user = User.objects.filter(username=username).first()
    if user is None or not can_view(request.user, user):
        return None
    return user


class RecapsView(APIView):
    """GET /api/recaps/?user=<username> — the recaps ready to watch:
    the newest month, quarter, half-year and year with enough in the
    diary, shortest first."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        user = viewed_user(request)
        if user is None:
            return Response({'detail': not_your_client_message},
                            status=status.HTTP_403_FORBIDDEN)
        today = timezone.localdate()
        ready = []
        for kind, start in latest(today):
            _, end = period_of(kind, start)
            days = logged_days(user, start, min(end, today))
            if len(days) >= MIN_LOGGED[kind]:
                ready.append({'kind': kind, 'start': start.isoformat(),
                              'title': title(kind, start)})
        return Response(ready)


class RecapView(APIView):
    """GET /api/recaps/<kind>/<start>/?user=<username> — one recap."""

    permission_classes = (IsAuthenticated,)

    def get(self, request, kind, start):
        user = viewed_user(request)
        if user is None:
            return Response({'detail': not_your_client_message},
                            status=status.HTTP_403_FORBIDDEN)
        today = timezone.localdate()
        try:
            start = date.fromisoformat(start)
        except ValueError:
            start = None
        data = None
        if start and period_of(kind, start) and is_open(kind, start, today):
            data = recap(user, kind, start, today)
        if data is None:
            return Response({'detail': not_ready_message},
                            status=status.HTTP_404_NOT_FOUND)
        return Response(data)
