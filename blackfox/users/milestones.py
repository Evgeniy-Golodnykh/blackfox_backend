"""GET /api/milestones/facts/ — what the app's medals count beyond the
diary and the workouts: check-ins, measurements, photos, the watch, the
course, «Знание дня», videos, share pictures, friends, the bot and Фокс.
Only dates and a number or two — the medals are computed in the app.

POST /api/milestones/event/ {"kind": "tip"|"video", "key"} — a fact read
or a video opened."""

from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from users.models import MilestoneEvent

GOOD_SLEEP = 4  # a check-in's sleep, 1–5


def record(user, kind, key, day=None):
    MilestoneEvent.objects.get_or_create(
        user=user, kind=kind, key=str(key)[:80],
        defaults={'date': day or timezone.localdate()})


def course_done(user):
    from course.models import Lesson, LessonRead

    total = Lesson.objects.filter(is_published=True).count()
    reads = LessonRead.objects.filter(user=user, lesson__is_published=True)
    if not total or reads.count() < total:
        return None
    return timezone.localdate(reads.order_by('-read_at')[0].read_at)


def facts(user):
    from activity.models import ActivityDay
    from aicoach.models import AiMemory, AiMessage
    from checkins.models import DailyCheckin, ProgressPhoto
    from coaching.models import Referral
    from training.models import BodyStatsDiary, FoodDiary

    events = {}
    for kind, day in MilestoneEvent.objects.filter(user=user).values_list(
            'kind', 'date').order_by('date'):
        events.setdefault(kind, []).append(day)
    eaten = dict(FoodDiary.objects.filter(
        user=user, calories_actual__gt=0).values_list(
        'date', 'calories_actual'))
    telegram = getattr(user, 'telegram', None)
    fox_days = sorted({timezone.localdate(t) for t in AiMessage.objects.filter(
        user=user, role=AiMessage.Role.USER).values_list(
        'created_at', flat=True)})
    return {
        'checkins': [{'date': d, 'good_sleep': s >= GOOD_SLEEP}
                     for d, s in DailyCheckin.objects.filter(user=user)
                     .order_by('date').values_list('date', 'sleep')],
        'measurements': [{'date': d, 'waist': w} for d, w in
                         BodyStatsDiary.objects.filter(user=user)
                         .order_by('date').values_list('date', 'waist')],
        'photos': sorted({timezone.localdate(t) for t in
                          ProgressPhoto.objects.filter(user=user)
                          .values_list('created_at', flat=True)}),
        # Days with the watch's burn and the food: the balance in kcal.
        'energy': [{'date': d, 'burned': b, 'eaten': round(eaten.get(d, 0))}
                   for d, b in ActivityDay.objects.filter(
                       user=user, calories_burned__gt=0).order_by('date')
                   .values_list('date', 'calories_burned')],
        'course_done': course_done(user),
        'tips': events.get(MilestoneEvent.Kind.TIP, []),
        'videos': events.get(MilestoneEvent.Kind.VIDEO, []),
        'shares': events.get(MilestoneEvent.Kind.SHARE, []),
        'friends': sorted(timezone.localdate(t) for t in
                          Referral.objects.filter(inviter=user)
                          .values_list('created_at', flat=True)),
        'telegram': (timezone.localdate(telegram.linked_at)
                     if telegram is not None and telegram.linked_at
                     else None),
        'fox_days': fox_days,
        'agreements': sorted(timezone.localdate(t) for t in
                             AiMemory.objects.filter(
                                 user=user,
                                 kind=AiMemory.Kind.AGREEMENT)
                             .values_list('created_at', flat=True)),
        'labs': sorted(user.lab_reports.values_list('taken', flat=True)),
    }


class FactsView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        return Response(facts(request.user))


class EventView(APIView):
    permission_classes = (IsAuthenticated,)
    KINDS = (MilestoneEvent.Kind.TIP, MilestoneEvent.Kind.VIDEO)

    def post(self, request):
        kind = request.data.get('kind')
        key = str(request.data.get('key') or '').strip()
        if kind not in self.KINDS or not key:
            return Response({'detail': 'Неизвестное событие.'},
                            status=status.HTTP_400_BAD_REQUEST)
        record(request.user, kind, key)
        return Response(status=status.HTTP_204_NO_CONTENT)
