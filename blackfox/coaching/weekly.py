from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import IsAdminOrCoach
from coaching.access import coach_of
from coaching.models import WeeklyAnswer, WeeklySurvey
from course.progress import zone_of
from programs.load import sessions_of
from programs.models import OwnWorkout, WorkoutLog


def window(survey):
    now = timezone.now().astimezone(zone_of(survey.client))
    if survey.enabled and (
        (now.weekday() == 6 and now.hour >= survey.hour)
        or (now.weekday() == 0 and now.hour < 22)
    ):
        return now.date() - timedelta(days=6 if now.weekday() == 6 else 7)
    return None


def summary(user, start):
    end = start + timedelta(days=6)
    own = OwnWorkout.objects.filter(user=user, done_on__range=(start, end))
    logs = WorkoutLog.objects.filter(user=user, done_on__range=(start, end))
    data = list(logs.values_list("actual_minutes", "effort"))
    data.extend(own.filter(done=True).values_list("minutes", "effort"))
    minutes = [m for m, _ in data if m]
    efforts = [e for _, e in data if e]
    pending = sum(
        1
        for day, _, log in sessions_of(user, end)
        if start <= day <= end and not log
    )
    return dict(
        done=len(data),
        total=len(data) + pending + own.filter(done=False).count(),
        minutes=sum(minutes) if minutes else None,
        partial=bool(minutes) and len(minutes) < len(data),
        rpe=round(sum(efforts) / len(efforts), 1) if efforts else None,
    )


class AnswerInput(serializers.Serializer):
    monday = serializers.DateField()
    survey = serializers.IntegerField()
    rating = serializers.IntegerField(min_value=1, max_value=5)
    feeling = serializers.IntegerField(min_value=1, max_value=5)
    changes = serializers.ChoiceField(choices=("yes", "no", "none"))
    note = serializers.CharField(
        max_length=1000, allow_blank=True, default=""
    )


class Setup(serializers.Serializer):
    enabled = serializers.BooleanField()
    hour = serializers.IntegerField(min_value=0, max_value=23)


class Review(serializers.Serializer):
    answer = serializers.IntegerField()
    reply = serializers.CharField(max_length=1000, required=False)


def payload(rows):
    return list(
        rows.values(
            "id",
            "survey__client_id",
            "monday",
            "created",
            "rating",
            "feeling",
            "changes",
            "note",
            "stats",
            "viewed",
            "reply",
        )
    )


def current_coach(user):
    # Re-check the relationship even if the request user has cached relations.
    return coach_of(get_user_model().objects.get(pk=user.pk))


class ClientWeekly(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        user = request.user
        survey = WeeklySurvey.objects.filter(
            client=user, coach=current_coach(user)
        ).first()
        if not survey:
            return Response({})
        return Response(
            dict(
                survey=survey.pk,
                monday=window(survey),
                answers=payload(survey.answers.all()[:8]),
            )
        )

    @transaction.atomic
    def post(self, request):
        form = AnswerInput(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        user = request.user
        survey = get_object_or_404(
            WeeklySurvey.objects.select_for_update(),
            pk=data.pop("survey"),
            client=user,
            coach=current_coach(user),
        )
        start = data.pop("monday")
        if window(survey) != start:
            raise ValidationError("Опрос закрыт")
        if not survey.answers.filter(monday=start).exists():
            survey.answers.create(
                monday=start, stats=summary(user, start), **data
            )
        return self.get(request)


class CoachWeekly(APIView):
    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get(self, request):
        coach = request.user
        active = WeeklySurvey.objects.filter(coach=coach).filter(
            Q(client__project_user__coach=coach)
            | Q(
                client__project_user__isnull=True,
                client__coach_link__coach=coach,
            )
        )
        latest = (
            WeeklyAnswer.objects.filter(survey_id=OuterRef("survey_id"))
            .order_by("-monday")
            .values("pk")[:1]
        )
        rows = WeeklyAnswer.objects.filter(survey__in=active).filter(
            Q(viewed=False) | Q(pk=Subquery(latest))
        )
        return Response(
            dict(
                settings=list(
                    active.values("client_id", "enabled", "hour")
                ),
                answers=payload(rows),
            )
        )

    @transaction.atomic
    def post(self, request):
        target = serializers.IntegerField().run_validation(
            request.data.get("client")
        )
        client = get_object_or_404(get_user_model(), pk=target)
        if coach_of(client) != request.user:
            raise PermissionDenied()
        if "answer" in request.data:
            form = Review(data=request.data)
            form.is_valid(raise_exception=True)
            data = form.validated_data
            answer = get_object_or_404(
                WeeklyAnswer.objects.select_for_update(),
                pk=data["answer"],
                survey__client=client,
                survey__coach=request.user,
            )
            if "reply" in data:
                if answer.reply and answer.reply != data["reply"]:
                    raise ValidationError("Ответ уже отправлен")
                answer.reply = data["reply"]
            answer.viewed = True
            answer.save(update_fields=["viewed", "reply"])
        else:
            form = Setup(data=request.data)
            form.is_valid(raise_exception=True)
            WeeklySurvey.objects.update_or_create(
                client=client,
                coach=request.user,
                defaults=form.validated_data,
            )
        return self.get(request)
