"""WHOOP readings by local wake date. Keep manual scores separate."""
from datetime import timedelta
from time import monotonic

from django.db import transaction
from django.utils.dateparse import parse_datetime
from django.utils.timezone import is_naive, now
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from checkins.models import WhoopNight
from coaching.access import target_user
from course.progress import zone_of
from programs import whoop
from programs.devices import number
from programs.import_whoop import pages
from programs.models import WhoopLink


def measurement(value):
    return None if value is None else number(value)


def duration(score):
    stages = score.get('stage_summary') or {}
    times = [stages.get('total_' + k + '_sleep_time_milli')
             for k in ('light', 'slow_wave', 'rem')]
    if None in times:
        return None
    ms = sum(number(t) for t in times)
    if ms > 86400000:
        raise ValueError
    return round(ms / 60000)


def sleep_details(score):
    stages = score.get('stage_summary') or {}
    result = {}
    for key, field in [('light', 'light_sleep'), ('deep', 'slow_wave_sleep'),
                       ('rem', 'rem_sleep'), ('awake', 'awake')]:
        value = stages.get('total_' + field + '_time_milli')
        if value is not None:
            result[key] = round(number(value) / 60000)
    if stages.get('disturbance_count') is not None:
        result['events'] = number(stages['disturbance_count'])
    for key in ('performance', 'efficiency', 'consistency'):
        value = score.get('sleep_' + key + '_percentage')
        if value is not None and number(value) <= 100:
            result[key] = round(value)
    need = score.get('sleep_needed') or {}
    parts = [need.get(k + '_milli') for k in (
        'baseline', 'need_from_sleep_debt', 'need_from_recent_strain',
        'need_from_recent_nap')]
    if None not in parts:
        total = sum(map(number, parts[:3])) - number(abs(parts[3]))
        if total >= 60000:
            result['needed'] = round(total / 60000)
    return result


def records(link, endpoint, end, deadline, window):
    for page in pages(link, endpoint, end, window, deadline):
        for row in page['records']:
            if row['user_id'] != link.member:
                raise whoop.WhoopError('conflict')
            if row['score_state'] == 'SCORED':
                yield row


def readings(link, window):
    end = now()
    deadline = monotonic() + 22
    scores = {r['sleep_id']: r['score'] for r in
              records(link, 'recovery', end, deadline, window)}
    for row in records(link, 'activity/sleep', end, deadline, window):
        if row['nap']:
            continue
        wake = parse_datetime(row['end'])
        if not wake or is_naive(wake):
            raise ValueError
        if not end - timedelta(days=window) < wake <= end:
            continue
        key = row['id']
        if not isinstance(key, str) or not 1 <= len(key) <= 128:
            raise ValueError
        score = scores.get(key) or {}
        recovery = measurement(score.get('recovery_score'))
        if recovery is not None and recovery > 100:
            raise ValueError
        fields = {'wake': wake, 'minutes': duration(row['score'])}
        fields['details'] = sleep_details(row['score'])
        if score:
            fields.update(
                recovery=None if score.get('user_calibrating') else recovery,
                hrv=measurement(score.get('hrv_rmssd_milli')),
                resting=measurement(score.get('resting_heart_rate')))
        yield key, fields


def report(user, owner):
    zone = zone_of(user)
    today = now().astimezone(zone).date()
    nights = WhoopNight.objects.filter(
        user=user, wake__gte=now() - timedelta(days=182)).order_by('-wake')
    days = {}
    for n in nights:
        date = n.wake.astimezone(zone).date()
        if date >= today - timedelta(days=179):
            days.setdefault(date, dict(date=date, minutes=n.minutes,
                                       recovery=n.recovery, hrv=n.hrv,
                                       details=n.details,
                                       resting=n.resting))
    connected = owner and whoop.enabled() and WhoopLink.objects.filter(
        user=user, member__isnull=False).exists()
    return Response(dict(connected=connected, today=today,
                         days=list(days.values())))


class NightsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = target_user(request)
        return report(user, user == request.user and user.role == 'user')

    @transaction.atomic
    def post(self, request):
        user = request.user
        if not whoop.enabled() or user.role != 'user':
            return Response(status=403)
        link = WhoopLink.objects.select_for_update().filter(
            user=user, member__isnull=False).first()
        if not link:
            return Response(status=403)
        try:
            recent = WhoopNight.objects.filter(
                user=user, wake__gte=now() - timedelta(days=3))
            window = 7 if recent.exists() else 60
            if request.query_params.get('history') == '1':
                window = 182
            rows = list(readings(link, window))
        except whoop.WhoopError as exc:
            if str(exc) == 'expired':
                link.outcome = 'expired'
                link.save(update_fields=['outcome'])
            return Response({'reason': str(exc)}, status=502)
        except (KeyError, AttributeError, ValueError, TypeError,
                OverflowError):
            return Response(status=502)
        for key, fields in rows:
            WhoopNight.objects.update_or_create(
                user=user, sleep_id=key, defaults=fields)
        return report(user, True)
