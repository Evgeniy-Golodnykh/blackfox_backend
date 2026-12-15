"""Food entered by hand: the day's totals for people without FatSecret.

One row per day (FoodDiary is unique per user and date), so a second
entry for the same day replaces the first. Once FatSecret is connected
its sync takes over from the latest day onwards.
"""

import datetime as dt

from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from course.progress import local_today
from training.models import FoodDiary, Project

LOOKBACK_DAYS = 90
fatsecret_linked_message = 'Еда приходит из FatSecret — вносите её там.'
future_date_message = 'Нельзя внести еду за будущий день.'
old_date_message = 'Можно внести еду только за последние 90 дней.'


class ManualFoodSerializer(serializers.Serializer):
    date = serializers.DateField()
    calories = serializers.IntegerField(min_value=0, max_value=10_000)
    protein = serializers.FloatField(min_value=0, max_value=1_000,
                                     required=False, allow_null=True)
    fat = serializers.FloatField(min_value=0, max_value=1_000,
                                 required=False, allow_null=True)
    carbohydrate = serializers.FloatField(min_value=0, max_value=1_000,
                                          required=False, allow_null=True)

    def validate_date(self, value):
        today = local_today(self.context['user'])
        if value > today:
            raise serializers.ValidationError(future_date_message)
        if value < today - dt.timedelta(LOOKBACK_DAYS):
            raise serializers.ValidationError(old_date_message)
        return value


def targets_of(user, date):
    from training.calories import apply_due, targets_on

    apply_due(user)
    project = Project.objects.filter(user=user).first()
    if project is None:
        return {}
    return {
        'calories_target': project.target_calories,
        'carbohydrate_target': project.target_carbohydrate,
        'fat_target': project.target_fat,
        'fiber_target': project.target_fiber,
        'protein_target': project.target_protein,
        'sugar_target': project.target_sugar,
        'weight_target': project.target_weight,
        **targets_on(project.changes.filter(status='applied'), date),
    }


class ManualFoodView(APIView):
    """POST /api/fooddiary/manual/ {date, calories, protein?, fat?,
    carbohydrate?} — the day's totals, for the signed-in user."""

    permission_classes = (IsAuthenticated,)

    def post(self, request):
        user = request.user
        if user.fatsecret_token and user.fatsecret_secret:
            return Response({'message': fatsecret_linked_message},
                            status=status.HTTP_400_BAD_REQUEST)
        serializer = ManualFoodSerializer(data=request.data,
                                          context={'user': user})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        values = {
            'calories_actual': data['calories'],
            'protein_actual': data.get('protein'),
            'fat_actual': data.get('fat'),
            'carbohydrate_actual': data.get('carbohydrate'),
            **targets_of(user, data['date']),
        }
        row, created = FoodDiary.objects.update_or_create(
            user=user, date=data['date'], defaults=values)
        return Response(
            {'id': row.id, 'date': row.date.isoformat(), 'created': created},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )
