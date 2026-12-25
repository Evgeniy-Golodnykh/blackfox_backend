"""One reading per local cycle start day. Never add workout calories."""
from datetime import timedelta
from time import monotonic

from django.db import connection, transaction
from django.utils.dateparse import parse_datetime
from django.utils.timezone import is_naive, now
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from activity.models import ActivityDay, WhoopCycle
from course.progress import local_today, zone_of
from programs import whoop
from programs.devices import number
from programs.import_whoop import pages
from programs.models import WhoopLink


_ready = False


def available():
    global _ready
    # The release workflow deploys containers before running migrations.
    if not _ready:
        tables = connection.introspection.table_names()
        _ready = WhoopCycle._meta.db_table in tables
    return _ready  # noqa: R504 (process cache after migration)


def sources(user, **dates):
    days = dict(ActivityDay.objects.filter(user=user, **dates).values_list(
        'date', 'calories_burned'))
    link = WhoopLink.objects.filter(user=user, member__isnull=False).first()
    cycles = {}
    if link and available():
        today = local_today(user)
        for c in WhoopCycle.objects.filter(user=user, member=link.member,
                                           **dates).order_by('start'):
            if c.partial and c.date != today:
                continue
            cycles[c.date] = c
        for date, c in cycles.items():
            if c.kcal:
                days[date] = c.kcal
    return days, cycles


def burned(user, **dates):
    days, _ = sources(user, **dates)
    return {d: v for d, v in days.items() if v > 0}


def readings(link):
    end = now()
    zone = zone_of(link.user)
    recent = WhoopCycle.objects.filter(
        user=link.user, member=link.member, start__gte=end - timedelta(days=3))
    window = 7 if recent.exists() else 60
    for page in pages(link, 'cycle', end, window, monotonic() + 22):
        for row in page['records']:
            if row['user_id'] != link.member:
                raise whoop.WhoopError('conflict')
            if row['score_state'] != 'SCORED':
                continue
            start = parse_datetime(row['start'])
            if not start or is_naive(start):
                raise ValueError
            if not end - timedelta(days=61) <= start <= end:
                continue
            score = row['score']
            kj = score.get('kilojoule')
            strain = score.get('strain')
            if strain is not None and number(strain) > 21:
                raise ValueError
            yield number(row['id']), dict(
                start=start, date=start.astimezone(zone).date(),
                partial=not row.get('end'), strain=strain,
                kcal=round(number(kj) / 4.184) if kj is not None else None)


class CycleSync(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        user = request.user
        if user.role != 'user' or not whoop.enabled():
            return Response(status=403)
        link = WhoopLink.objects.select_for_update().filter(
            user=user, member__isnull=False).first()
        if not link:
            return Response(status=403)
        if not available():
            return Response(status=503)
        try:
            rows = list(readings(link))
        except whoop.WhoopError as exc:
            if str(exc) == 'expired':
                link.outcome = 'expired'
                link.save(update_fields=['outcome'])
            return Response(status=502)
        except (KeyError, ValueError, TypeError, OverflowError,
                AttributeError):
            return Response(status=502)
        for key, fields in rows:
            WhoopCycle.objects.update_or_create(
                user=user, member=link.member, cycle=key, defaults=fields)
        return Response({'count': len(rows)})
