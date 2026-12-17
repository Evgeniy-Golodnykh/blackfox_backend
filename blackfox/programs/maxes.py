"""«Мои максимумы» — hard sets (weight × reps) the client wrote down. The
estimate and the kilos for a workout's percentages are the app's: here is
only what the client typed."""

from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from coaching.access import target_user
from course.progress import local_today
from programs.models import LiftMax


class LiftMaxSerializer(serializers.ModelSerializer):
    weight = serializers.DecimalField(
        max_digits=5, decimal_places=2, min_value=1, max_value=600,
        coerce_to_string=False)

    class Meta:
        model = LiftMax
        fields = ('id', 'exercise', 'name', 'weight', 'reps', 'done_on')
        read_only_fields = ('done_on',)


class LiftMaxesView(APIView):
    """GET /api/training/maxes/ — every set, the newest first;
    `?user=<username>` — a client's, for their coach or an admin (read
    only). POST — a new set for today (always one's own); the same
    exercise again today replaces it."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        rows = LiftMax.objects.filter(user=target_user(request))
        return Response(LiftMaxSerializer(rows, many=True).data)

    def post(self, request):
        serializer = LiftMaxSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        row, created = LiftMax.objects.update_or_create(
            user=request.user, exercise=data.pop('exercise'),
            done_on=local_today(request.user), defaults=data)
        return Response(
            LiftMaxSerializer(row).data,
            status=status.HTTP_201_CREATED if created
            else status.HTTP_200_OK)


class LiftMaxView(APIView):
    """DELETE /api/training/maxes/<pk>/ — only one's own; the set before
    it counts again."""

    permission_classes = (IsAuthenticated,)

    def delete(self, request, pk):
        get_object_or_404(LiftMax, user=request.user, pk=pk).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
