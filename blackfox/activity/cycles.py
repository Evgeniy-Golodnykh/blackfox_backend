"""One reading per local cycle start day. Never add workout calories."""
from datetime import timedelta
from time import monotonic

from django.db import connection, transaction
from django.utils.dateparse import parse_datetime
from django.utils.timezone import is_naive, now
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from activity import providers
from activity.models import ActivityDay, WhoopCycle, CycleSteps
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
    config = providers.choices(user)
    if config.get('energy') in ('off', 'whoop', 'garmin'):
        days.clear()
    link = WhoopLink.objects.filter(user=user, member__isnull=False).first()
    cycles = {}
    if link and available():
        today = local_today(user)
        rows = WhoopCycle.objects.filter(user=user, member=link.member,
                                         **dates).order_by('start')
        if providers.ready():
            rows = rows.select_related('walking')
        for c in rows:
            if c.partial and c.date != today:
                continue
            mask(c, providers.selected(config, 'cycles'))
            cycles[c.date] = c
        for date, c in cycles.items():
            if c.kcal:
                days[date] = c.kcal
    return days, cycles


def burned(user, **dates):
    days, _ = sources(user, **dates)
    return {d: v for d, v in days.items() if v > 0}


def mask(c, keys):
    if 'energy' not in keys:
        c.kcal = None
    if 'strain' not in keys:
        c.strain = None
    c.steps = None
    if 'steps' in keys and providers.ready():
        c.steps = getattr(getattr(c, 'walking', None), 'count', None)


def readings(link, history=False):
    end = now()
    zone = zone_of(link.user)
    # Recent cycles include the open cycle. Avoid relying on date filters
    # or pagination for the first screen and regular foreground refresh.
    window = {'1': 182, '28': 28}.get(history)
    deadline = monotonic() + 22
    rows = collect(link, zone, end, window, deadline)
    today = end.astimezone(zone).date()
    if not any(item['date'] == today for item in rows.values()):
        recent = collect(link, zone, end, 8, deadline)
        rows.update(recent)
    return rows.items()


def collect(link, zone, end, window, deadline):
    rows = {}
    invalid = False
    for page in pages(link, 'cycle', end, window, deadline):
        for row in page['records']:
            if row['user_id'] != link.member:
                raise whoop.WhoopError('conflict')
            try:
                entry = parse_cycle(row, zone, end)
            except (KeyError, ValueError, OverflowError, TypeError):
                invalid = True
                continue
            if entry:
                key, fields = entry
                rows[key] = fields
    if invalid and not rows and window == 8:
        raise ValueError
    return rows


def cycle_id(value):
    # Cycle identifiers are opaque signed int64 values, not measurements.
    if isinstance(value, str) and value.isascii():
        digits = value[1:] if value.startswith('-') else value
        if digits.isdecimal() and len(digits) <= 19:
            value = int(value)
    if type(value) is not int or not -(2**63) <= value < 2**63:
        raise ValueError
    return value


def parse_cycle(row, zone, end):
    start = parse_datetime(row['start'])
    if not start or is_naive(start):
        raise ValueError
    if not end - timedelta(days=183) <= start <= end:
        return None
    key = cycle_id(row['id'])
    steps = row.get('step_count')
    score = row.get('score') if row.get('score_state') == 'SCORED' else {}
    if not isinstance(score, dict):
        score = {}
    if steps is None:
        steps = score.get('step_count')
    fields = dict(start=start, date=start.astimezone(zone).date(),
                  partial=not row.get('end'), steps=steps)
    add_score(fields, score)
    if not score and steps is None:
        return None
    return key, fields


def add_score(fields, score):
    if score.get('strain') is not None:
        strain = number(score['strain'])
        if strain > 21:
            raise ValueError
        fields['strain'] = strain
    if score.get('kilojoule') is not None:
        fields['kcal'] = round(number(score['kilojoule']) / 4.184)
    elif 'kilojoule' in score:
        fields['kcal'] = None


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
        keys = providers.selected(providers.choices(user), 'cycles')
        if not keys:
            return Response({'count': 0})
        try:
            history = request.query_params.get('history')
            rows = list(readings(link, history))
        except whoop.WhoopError as exc:
            if str(exc) == 'expired':
                link.outcome = 'expired'
                link.save(update_fields=['outcome'])
            return Response({'reason': str(exc)}, status=502)
        except (KeyError, ValueError, TypeError, OverflowError,
                AttributeError):
            return Response({'reason': 'invalid_cycle'}, status=502)
        latest = store_cycles(link, rows, keys)
        return Response({'count': len(rows), 'latest': latest})


def store_cycles(link, rows, keys):
    user = link.user
    for key, fields in rows:
        save_cycle(link, key, fields.copy(), keys)
    today = local_today(user)
    latest = max((fields['date'] for _, fields in rows
                  if visible(fields, keys, today)),
                 default=None)
    if latest and latest >= today - timedelta(days=1):
        providers.mark(user, 'cycles')
    return latest


def visible(fields, keys, today):
    if fields['partial'] and fields['date'] != today:
        return False
    return any(fields.get('kcal' if k == 'energy' else k) is not None
               for k in keys)


def save_cycle(link, key, fields, keys):
    steps = fields.pop('steps')
    if 'energy' not in keys:
        fields.pop('kcal', None)
    if 'strain' not in keys:
        fields.pop('strain', None)
    cycle, _ = WhoopCycle.objects.update_or_create(
        user=link.user, member=link.member, cycle=key, defaults=fields)
    if 'steps' in keys and providers.ready() and type(steps) is int:
        if 0 <= steps < 2**31:
            CycleSteps.objects.update_or_create(
                cycle=cycle, defaults={'count': steps})
