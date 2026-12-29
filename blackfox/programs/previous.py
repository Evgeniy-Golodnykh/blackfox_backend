"""Last completed sets per movement across the athlete's diaries."""
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from coaching.access import target_user
from course.progress import local_today
from programs.models import OwnWorkout, WorkoutLog
from programs.progress import catalog, normalized


class Cutoff(serializers.Serializer):
    date = serializers.DateField()
    program = serializers.CharField(max_length=150)
    day = serializers.IntegerField(min_value=0)


def update_best(best, canonical, row):
    if row['unit'] != 'повт':
        return
    for item in row['sets']:
        if item.get('kg') and item.get('value'):
            key = (canonical, item['value'])
            best[key] = max(best.get(key, 0), item['kg'])


def previous(user, date, program, day):
    filters = dict(user=user, done_on__lte=min(date, local_today(user)))
    planned = WorkoutLog.objects.filter(**filters)
    own = OwnWorkout.objects.filter(**filters, done=True)
    if program == '@own':
        current = own.filter(pk=day)
        own = own.exclude(pk=day)
    else:
        identity = dict(day__program__slug=program, day__day=day)
        current = planned.filter(**identity)
        planned = planned.exclude(**identity)
    # No start time is available for a manual set. Within one day,
    # use save order and exclude ties rather than looking ahead.
    cutoff = current.filter(done_on=date).values_list(
        'updated_at', flat=True).first()
    if cutoff:
        planned = planned.exclude(done_on=date, updated_at__gte=cutoff)
        own = own.exclude(done_on=date, updated_at__gte=cutoff)
    names = catalog()
    latest = {}
    best = {}
    for qs, title in ((planned, 'day__program__title'), (own, 'title')):
        for when, updated, label, rows in qs.exclude(
                exercises=[]).values_list('done_on', 'updated_at', title,
                                          'exercises').iterator():
            for row in rows:
                if not row.get('sets'):
                    continue
                token = normalized(row['name'])
                canonical = names.get(token, row['name'])
                if not canonical:
                    continue
                key = (normalized(canonical), row['unit'])
                update_best(best, canonical, row)
                stamp = (when, updated)
                if key in latest and latest[key][0] >= stamp:
                    continue
                latest[key] = (stamp, dict(
                    name=canonical, unit=row['unit'], sets=row['sets'],
                    date=when, source=label or 'Своя тренировка'))
    used = {value['name'] for _, value in latest.values()}
    aliases = {k: v for k, v in names.items() if v in used or v is None}
    return {'aliases': aliases, 'items': [v for _, v in latest.values()],
            'best': [dict(name=n, reps=r, kg=w)
                     for (n, r), w in best.items()]}


class PreviousView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        params = Cutoff(data=request.query_params)
        params.is_valid(raise_exception=True)
        user = target_user(request)
        return Response(previous(user, **params.validated_data))
