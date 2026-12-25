"""WHOOP readings by local wake date. Keep manual scores separate."""
from datetime import timedelta
from time import monotonic

from django.db import transaction
from django.utils.dateparse import parse_datetime
from django.utils.timezone import is_naive, now
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from activity import providers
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


EXTRA = {'spo2': 'spo2_percentage', 'temperature': 'skin_temp_celsius',
         'breathing': 'respiratory_rate'}


def extra_fields(score, sleep, keys):
    result = sleep_details(sleep) if 'sleep' in keys else {}
    for key, field in EXTRA.items():
        value = (sleep if key == 'breathing' else score).get(field)
        if key in keys and value is not None:
            result[key] = round(number(value), 2)
    return result


def readings(link, window, keys):
    end = now()
    deadline = monotonic() + 22
    scores = recoveries(link, end, deadline, window, keys)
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
        yield key, night_fields(score, row, wake, keys)


def night_fields(score, row, wake, keys):
    recovery = measurement(score.get('recovery_score'))
    if recovery is not None and recovery > 100:
        raise ValueError
    fields = {'wake': wake}
    if 'sleep' in keys:
        fields['minutes'] = duration(row['score'])
    fields['details'] = extra_fields(score, row['score'], keys)
    if score:
        fields.update(
            recovery=None if score.get('user_calibrating') else recovery,
            hrv=measurement(score.get('hrv_rmssd_milli')),
            resting=measurement(score.get('resting_heart_rate')))
    for field in ('recovery', 'hrv', 'resting'):
        if field not in keys:
            fields.pop(field, None)
    return fields


def night_days(user, start, end):
    zone = zone_of(user)
    bounds = (start - timedelta(days=1), end + timedelta(days=1))
    nights = WhoopNight.objects.filter(
        user=user, wake__date__range=bounds).order_by('-wake')
    keys = providers.selected(providers.choices(user), 'nights')
    days = {}
    for n in nights:
        date = n.wake.astimezone(zone).date()
        if start <= date <= end:
            details = {k: v for k, v in n.details.items()
                       if (k if k in EXTRA else 'sleep') in keys}
            values = {k: getattr(n, k) if k in keys else None
                      for k in ('recovery', 'resting', 'hrv')}
            days.setdefault(date, dict(
                date=date, details=details, **values,
                minutes=n.minutes if 'sleep' in keys else None))
    return days


def report(user, owner):
    zone = zone_of(user)
    today = now().astimezone(zone).date()
    days = night_days(user, today - timedelta(days=179), today)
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
        keys = providers.selected(providers.choices(user), 'nights')
        if not keys:
            return report(user, True)
        try:
            recent = WhoopNight.objects.filter(
                user=user, wake__gte=now() - timedelta(days=3))
            window = 7 if recent.exists() else 60
            if request.query_params.get('history') == '1':
                window = 182
            rows = list(readings(link, window, keys))
        except whoop.WhoopError as exc:
            if str(exc) == 'expired':
                link.outcome = 'expired'
                link.save(update_fields=['outcome'])
            return Response({'reason': str(exc)}, status=502)
        except (KeyError, AttributeError, ValueError, TypeError,
                OverflowError):
            return Response(status=502)
        old = dict(WhoopNight.objects.filter(
            user=user, sleep_id__in=[key for key, _ in rows]
        ).values_list('sleep_id', 'details'))
        for key, fields in rows:
            fields['details'] = {**old.get(key, {}), **fields['details']}
            WhoopNight.objects.update_or_create(
                user=user, sleep_id=key, defaults=fields)
        providers.mark(user, 'nights')
        return report(user, True)


def recoveries(link, end, deadline, window, keys):
    if not set(keys) - {'sleep', 'breathing'}:
        return {}
    rows = records(link, 'recovery', end, deadline, window)
    return {r['sleep_id']: r['score'] for r in rows}
