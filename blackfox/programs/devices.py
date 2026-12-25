"""Internal ingestion only. Caller must resolve owner via an authenticated
provider binding. Never expose this directly as a public webhook.
"""
from datetime import datetime, timedelta, timezone
from math import isfinite

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone as clock
from django.utils.dateparse import parse_datetime

from course.progress import zone_of
from programs.models import DeviceSession, OwnWorkout, WorkoutLog

SPORT = {
    'running': 'run', 'trail_running': 'run', 'cycling': 'bike',
    'swimming': 'swim', 'yoga': 'yoga', 'strength_training': 'strength',
    'weightlifting': 'strength', 'functional_fitness': 'functional',
    'crossfit': 'crossfit', 'hyrox': 'hyrox',
}


def number(n):
    if type(n) not in (int, float) or not isfinite(n) or n < 0:
        raise ValueError('Invalid measurement')
    return n


def summary(source, row):
    if source == 'whoop':
        key = row['id']
        start = parse_datetime(row['start'])
        end = parse_datetime(row['end'])
        sport = (row.get('sport_name') or '').replace('-', '_')
        data = row.get('score') if row.get('score_state') == 'SCORED' else {}
        data = data or {}
        energy = data.get('kilojoule')
        metrics = dict(distance_m=data.get('distance_meter'),
                       avg_hr=data.get('average_heart_rate'),
                       max_hr=data.get('max_heart_rate'),
                       strain=data.get('strain'),
                       kcal=None if energy is None else number(energy) / 4.184)
        zones = data.get('zone_durations') or {}
        for i, name in enumerate('zero one two three four five'.split()):
            ms = zones.get('zone_' + name + '_milli')
            if ms is not None:
                metrics['z' + str(i)] = number(ms) / 1000
    elif source == 'garmin':
        # Provisional activity summary contract. Verify with portal fixtures.
        key = row['activityId']
        start = datetime.fromtimestamp(number(row['startTimeInSeconds']),
                                       tz=timezone.utc)
        end = start + timedelta(seconds=number(row['durationInSeconds']))
        sport = row.get('activityType')
        metrics = dict(distance_m=row.get('distanceInMeters'),
                       avg_hr=row.get('averageHeartRateInBeatsPerMinute'),
                       max_hr=row.get('maxHeartRateInBeatsPerMinute'),
                       active_kcal=row.get('activeKilocalories'))
    else:
        raise ValueError('Unknown source')
    if type(key) not in (int, str) or not 1 <= len(str(key).strip()) <= 128:
        raise ValueError('Invalid session id')
    if not start or not end or clock.is_naive(start) or clock.is_naive(end):
        raise ValueError('Missing timezone')
    if not 0 < (end - start).total_seconds() <= 86400 or end > clock.now():
        raise ValueError('Expected a completed workout of up to 24 hours')
    kind = SPORT.get((sport or '').lower().replace(' ', '_'), 'other')
    return str(key).strip(), dict(
        started=start, ended=end, kind=kind,
        metrics={k: number(v) for k, v in metrics.items() if v is not None},
    )


def client(user):
    return get_user_model().objects.select_for_update().get(
        pk=user.pk, role='user', is_active=True)


@transaction.atomic
def ingest(user, source, row):
    key, values = summary(source, row)
    return DeviceSession.objects.update_or_create(
        user=client(user), source=source, external_id=key, defaults=values)


def candidates(session):
    user = session.user
    day = session.started.astimezone(zone_of(user)).date()
    return {
        'devices': DeviceSession.objects.filter(
            user=user, started__lt=session.ended,
            ended__gt=session.started).exclude(pk=session.pk),
        'own': OwnWorkout.objects.filter(user=user, done_on=day),
        'logs': WorkoutLog.objects.filter(user=user, done_on=day),
    }


@transaction.atomic
def confirm(user, pk, *, own_id=None, log_id=None, separate=False,
            reviewed_ids=None):
    """Link an existing diary entry or explicitly confirm a separate session.
    A later replay must not overwrite edits or recreate deleted diary entries.
    """
    user = client(user)
    session = DeviceSession.objects.select_for_update().get(user=user, pk=pk)
    if session.reviewed_at:
        return session
    if sum((own_id is not None, log_id is not None, separate is True)) != 1:
        raise ValueError('Choose exactly one reconciliation action')
    matches = candidates(session)
    if own_id is not None:
        session.own = matches['own'].get(pk=own_id, done=True)
    elif log_id is not None:
        session.log = matches['logs'].get(pk=log_id)
    else:
        conflicts = {key: sorted(group.values_list('pk', flat=True))
                     for key, group in matches.items()}
        if any(conflicts.values()) and conflicts != reviewed_ids:
            raise ValueError('Review possible duplicates first')
        elapsed = (session.ended - session.started).total_seconds()
        session.own = OwnWorkout.objects.create(
            user=user, kind=session.kind, done=True,
            minutes=max(1, int(elapsed / 60 + .5)),
            done_on=session.started.astimezone(zone_of(user)).date())
    session.reviewed_at = clock.now()
    session.save(update_fields=['own', 'log', 'reviewed_at'])
    return session
