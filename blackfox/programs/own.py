"""The client's own workouts — the ones outside the programs (a run, the
gym, a match) — for the single training calendar. Past dates are done
workouts; future ones are planned."""

from datetime import timedelta

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from coaching.access import target_user
from course.progress import local_today
from programs.execution import ExerciseResult
from programs.models import OwnWorkout

REACH_DAYS = 366
far_date_message = 'Выберите дату не дальше чем через год от сегодня.'
bad_range_message = 'Укажите даты в виде ГГГГ-ММ-ДД.'
early_done_message = 'Отметить можно в день тренировки или после.'


class OwnWorkoutSerializer(serializers.ModelSerializer):
    version = serializers.SerializerMethodField()

    def get_version(self, obj):
        return obj.updated_at.isoformat()

    label = serializers.CharField(read_only=True)
    exercises = serializers.ListField(child=ExerciseResult(), required=False,
                                      max_length=100)

    class Meta:
        model = OwnWorkout
        fields = ('version', 'id', 'done_on', 'kind', 'title', 'label',
                  'minutes',
                  'result', 'feel', 'note', 'done', 'effort', 'exercises')
        extra_kwargs = {'done': {'required': False}}

    def validate_done_on(self, value):
        today = local_today(self.context['request'].user)
        if abs((value - today).days) > REACH_DAYS:
            raise serializers.ValidationError(far_date_message)
        return value

    def validate_title(self, value):
        return value.strip()

    def validate(self, data):
        today = local_today(self.context['request'].user)
        on = data.get('done_on') or getattr(self.instance, 'done_on', None)
        if self.instance is None and 'done' not in data:
            # Added afterwards — done; added ahead — planned.
            data['done'] = on <= today
        if data.get('done') and on > today:
            raise serializers.ValidationError(
                {'done': [early_done_message]})
        if 'done_on' in data and on > today and 'done' not in data:
            data['done'] = False  # moved ahead: planned again
        return data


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
        from programs.import_whoop import linked_readings
        linked = linked_readings(user, 'own', rows)
        result = OwnWorkoutSerializer(rows, many=True).data
        for row in result:
            if row['id'] in linked:
                row['sensors'] = linked[row['id']]
        return Response(result)

    def post(self, request):
        serializer = OwnWorkoutSerializer(data=request.data,
                                          context={'request': request})
        serializer.is_valid(raise_exception=True)
        op = request.data.get('operation')
        if op is not None:
            op = serializers.CharField(max_length=96).run_validation(op)
            row, created = OwnWorkout.objects.get_or_create(
                user=request.user, operation=op,
                defaults=serializer.validated_data)
            if not created and any(getattr(row, k) != v for k, v
                                   in serializer.validated_data.items()):
                return Response({'detail': 'Тренировка уже сохранена',
                                 'current': OwnWorkoutSerializer(row).data},
                                status=409)
            return Response(OwnWorkoutSerializer(row).data,
                            status=201 if created else 200)
        serializer.save(user=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class OwnWorkoutView(APIView):
    """PATCH / DELETE /api/training/own/<pk>/ — only one's own."""

    permission_classes = (IsAuthenticated,)

    @transaction.atomic
    def patch(self, request, pk):
        row = get_object_or_404(own_of(request.user).select_for_update(),
                                pk=pk)
        version = row.updated_at.isoformat()
        if request.data.get('version', version) != version:
            return Response({'detail': 'Тренировка уже изменена',
                             'current': OwnWorkoutSerializer(row).data},
                            status=409)
        serializer = OwnWorkoutSerializer(row, data=request.data,
                                          partial=True,
                                          context={'request': request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    def delete(self, request, pk):
        get_object_or_404(own_of(request.user), pk=pk).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
