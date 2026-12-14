"""The client's own workouts — the ones outside the programs (a run, the
gym, a match) — for the single training calendar. Past dates are done
workouts; future ones are planned."""

from datetime import timedelta

from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from coaching.access import target_user
from course.progress import local_today
from programs.models import OwnWorkout

REACH_DAYS = 366
far_date_message = 'Выберите дату не дальше чем через год от сегодня.'
bad_range_message = 'Укажите даты в виде ГГГГ-ММ-ДД.'


class OwnWorkoutSerializer(serializers.ModelSerializer):
    label = serializers.CharField(read_only=True)

    class Meta:
        model = OwnWorkout
        fields = ('id', 'done_on', 'kind', 'title', 'label', 'minutes',
                  'result', 'feel', 'note')

    def validate_done_on(self, value):
        today = local_today(self.context['request'].user)
        if abs((value - today).days) > REACH_DAYS:
            raise serializers.ValidationError(far_date_message)
        return value

    def validate_title(self, value):
        return value.strip()


def own_of(user):
    return OwnWorkout.objects.filter(user=user)


class OwnWorkoutsView(APIView):
    """GET /api/training/own/?from=&to= — the client's own workouts in
    those dates (by default the last four months and the next two);
    `?user=<username>` — a client's, for their coach or an admin (read
    only). POST — add one (always one's own)."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        user = target_user(request)
        today = local_today(user)
        field = serializers.DateField()
        try:
            start = field.to_internal_value(
                request.query_params.get('from')
                or str(today - timedelta(days=120)))
            end = field.to_internal_value(
                request.query_params.get('to')
                or str(today + timedelta(days=60)))
        except serializers.ValidationError:
            return Response({'detail': bad_range_message},
                            status=status.HTTP_400_BAD_REQUEST)
        rows = own_of(user).filter(done_on__range=(start, end))
        return Response(OwnWorkoutSerializer(rows, many=True).data)

    def post(self, request):
        serializer = OwnWorkoutSerializer(data=request.data,
                                          context={'request': request})
        serializer.is_valid(raise_exception=True)
        serializer.save(user=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class OwnWorkoutView(APIView):
    """PATCH / DELETE /api/training/own/<pk>/ — only one's own."""

    permission_classes = (IsAuthenticated,)

    def patch(self, request, pk):
        row = get_object_or_404(own_of(request.user), pk=pk)
        serializer = OwnWorkoutSerializer(row, data=request.data,
                                          partial=True,
                                          context={'request': request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    def delete(self, request, pk):
        get_object_or_404(own_of(request.user), pk=pk).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
