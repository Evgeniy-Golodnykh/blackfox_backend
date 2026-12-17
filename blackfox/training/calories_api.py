from datetime import timedelta

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import IsAdminOrCoach
from course.progress import local_today
from training import calories, too_little
from training.models import Project

stale_message = 'Цифры уже изменились. Откройте экран заново.'
not_yours_message = 'План этого клиента ведёт другой тренер.'


class ActionSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=('apply', 'later', 'cancel'))
    calories = serializers.IntegerField(required=False)


class CalorieReviewView(APIView):
    """GET /api/calories/<username>/ — the review for the coach.
    POST {action: apply, calories} | {action: later} | {action: cancel}."""

    permission_classes = (IsAdminOrCoach,)

    def project(self, username):
        project = get_object_or_404(
            Project.objects.select_related('user'), user__username=username)
        viewer = self.request.user
        if not viewer.is_admin and project.coach_id != viewer.pk:
            raise PermissionDenied(not_yours_message)
        calories.apply_due(project.user)
        project.refresh_from_db()
        return project

    def get(self, request, username):
        project = self.project(username)
        return Response(calories.review(project.user, project))

    def post(self, request, username):
        project = self.project(username)
        serializer = ActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        today = local_today(project.user)
        if data['action'] == 'cancel':
            project.changes.filter(status=calories.PENDING).delete()
        else:
            now = calories.review(project.user, project, today)
            if now['state'] != 'offer':
                raise ValidationError({'message': stale_message})
            if data['action'] == 'later':
                calories.new_change(
                    project, calories.plan_of(project), request.user,
                    today + timedelta(calories.LATER_DAYS), calories.LATER)
            else:
                plan = next((o for o in now['options']
                             if o['calories'] == data.get('calories')), None)
                if plan is None:
                    raise ValidationError({'message': stale_message})
                calories.new_change(project, plan, request.user,
                                    today + timedelta(1), calories.PENDING)
        return Response(calories.review(project.user, project, today))


class MyPlanChangeView(APIView):
    """GET /api/calories/mine/ — the client's «Тренер обновил план», or
    null. POST — read."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        change = calories.card_for(request.user)
        return Response({
            'change': calories.change_row(change) if change else None})

    def post(self, request):
        change = calories.card_for(request.user)
        if change:
            change.seen_at = timezone.now()
            change.save(update_fields=['seen_at'])
        return Response({'change': None})


class TooLittleView(CalorieReviewView):
    """GET /api/calories/<username>/too-little/ — the coach's «Слишком
    мало». POST — asked or «Не сейчас»: quiet for a week."""

    def get(self, request, username):
        project = self.project(username)
        return Response(too_little.review(
            project.user, project, local_today(project.user)))

    def post(self, request, username):
        project = self.project(username)
        too_little.pause(project, too_little.COACH,
                         local_today(project.user))
        return Response({'state': 'quiet'})


class MyTooLittleView(APIView):
    """GET /api/calories/mine/too-little/ — {show}. POST — closed."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        project = Project.objects.filter(user=request.user).first()
        return Response({'show': too_little.client_hint(
            request.user, project, local_today(request.user))})

    def post(self, request):
        project = Project.objects.filter(user=request.user).first()
        if project:
            too_little.pause(project, too_little.CLIENT,
                             local_today(request.user))
        return Response({'show': False})
