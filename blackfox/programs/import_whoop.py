"""Client-initiated WHOOP v2 import, with conservative diary matching."""
from collections import Counter
from datetime import timedelta
from time import monotonic
from urllib.parse import urlencode

from django.db import IntegrityError, transaction
from django.utils.timezone import now
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from coaching.access import target_user
from course.progress import local_today, zone_of
from programs import whoop
from programs.devices import candidates, client, confirm, ingest, summary
from programs.load import sessions_of
from activity import providers
from programs.models import DeviceSession, WhoopLink, WorkoutLog


def day_of(s):
    if not hasattr(s.user, '_device_zone'):
        s.user._device_zone = zone_of(s.user)
    return s.started.astimezone(s.user._device_zone).date()


def minutes(s):
    return max(1, round((s.ended - s.started).total_seconds() / 60))


def collect(page, link, end, rows):
    for row in page['records']:
        if row['user_id'] != link.member:
            raise whoop.WhoopError('conflict')
        if row.get('score_state') != 'SCORED':
            continue
        key, values = summary('whoop', row)
        if end - timedelta(days=7) <= values['started'] <= end:
            rows[key] = row


def fetch(link):
    end = now()
    rows = {}
    for page in pages(link, 'activity/workout', end, 7, monotonic() + 22):
        collect(page, link, end, rows)
    return list(rows.values())


def pages(link, endpoint, end, days, deadline):
    params = {'limit': 25}
    if days is not None:
        params.update(start=(end - timedelta(days=days)).isoformat(),
                      end=end.isoformat())
    token = whoop.access_token(link)
    refreshed = False
    for _ in range(12):
        if monotonic() > deadline:
            break
        path = f'/developer/v2/{endpoint}?' + urlencode(params)
        try:
            page = whoop.remote('GET', path, token)
        except whoop.WhoopError as error:
            if refreshed or str(error) != 'expired':
                raise
            token = whoop.access_token(link, force=True)
            refreshed = True
            continue
        yield page
        if days is None or not page.get('next_token'):
            return
        params['nextToken'] = page['next_token']
    raise whoop.WhoopError('unavailable')


def plans_for(user):
    plans = {}
    for date, day, log in sessions_of(user, local_today(user)):
        if not log and not day.reported_skip:
            plans.setdefault(date, []).append(day)
    return plans


def options(s, plans):
    date = day_of(s)
    matches = candidates(s)
    choices = []
    for day in plans.get(date, []):
        choices.append(('plan', day.pk, day.program.title + ' · ' + day.title))
    for log in matches['logs'].select_related('day'):
        choices.append(('log', log.pk, 'Выполнено · ' + log.day.title))
    for own in matches['own'].filter(done=True):
        choices.append(('own', own.pk, 'В дневнике · ' + own.label))
    ids = {k: sorted(q.values_list('pk', flat=True))
           for k, q in matches.items()}
    return choices, ids


def attach(s, kind, pk, ids):
    if kind == 'plan':
        log = WorkoutLog.objects.create(user=s.user, day_id=pk,
                                        done_on=day_of(s),
                                        actual_minutes=minutes(s))
        return confirm(s.user, s.pk, log_id=log.pk)
    if kind == 'own':
        return confirm(s.user, s.pk, own_id=pk)
    if kind == 'log':
        return confirm(s.user, s.pk, log_id=pk)
    return confirm(s.user, s.pk, separate=True, reviewed_ids=ids)


def exact(day, s):
    names = {s.get_kind_display().lower(), s.kind}
    if s.kind == 'run':
        names.update(('running', 'пробежка'))
    return (s.kind != 'other' and day.title.strip().lower() in names
            and day.minutes and abs(day.minutes - minutes(s)) <= 5)


@transaction.atomic
def store(user, rows):
    client(user)
    sessions = [ingest(user, 'whoop', row)[0] for row in rows]
    counts = Counter(day_of(s) for s in sessions)
    plans = plans_for(user)
    for s in sessions:
        if s.reviewed_at or counts[day_of(s)] > 1:
            continue
        choices, ids = options(s, plans)
        if any(ids.values()):
            continue
        days = plans.get(day_of(s), [])
        if not choices:
            attach(s, 'separate', None, ids)
        elif len(days) == 1 and exact(days[0], s):
            attach(s, 'plan', days[0].pk, ids)


def reading(s):
    return dict(id=s.pk, date=day_of(s), start=s.started, minutes=minutes(s),
                title=s.get_kind_display(), metrics=s.metrics)


def feed(user, owner, limit=30):
    link = owner and WhoopLink.objects.filter(
        user=user, member__isnull=False).first()
    qs = DeviceSession.objects.filter(
        user=user, source='whoop').select_related(
            'log__day', 'own').order_by('-started')
    pending = []
    if link:
        plans = plans_for(user)
        for s in qs.filter(reviewed_at=None)[:30]:
            choices, ids = options(s, plans)
            pending.append(dict(reading(s), choices=choices, matches=ids))
    entries = []
    matched = qs.exclude(log=None, own=None).exclude(reviewed_at=None)
    for s in matched[:limit]:
        title = s.log.day.title if s.log else s.own.label
        entries.append(dict(reading(s), target=title))
    return Response(dict(connected=bool(link), pending=pending,
                         entries=entries, total=matched.count()))


@transaction.atomic
def sync(user):
    link = WhoopLink.objects.select_for_update().filter(
        user=user, member__isnull=False).first()
    if not link or not whoop.enabled():
        return Response(status=403)
    if not providers.selected(providers.choices(user), 'workouts'):
        return feed(user, True)
    try:
        rows = fetch(link)
        store(user, rows)
        providers.mark(user, 'workouts')
    except whoop.WhoopError as exc:
        if str(exc) == 'expired':
            link.outcome = 'expired'
            link.save(update_fields=['outcome'])
        return Response({'reason': str(exc)}, status=502)
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return Response(status=502)
    return feed(user, True)


@transaction.atomic
def resolve(user, data):
    client(user)
    s = DeviceSession.objects.select_for_update().filter(
        pk=data['id'], user=user, source='whoop', reviewed_at=None).first()
    if not s:
        return Response(status=409)
    choices, ids = options(s, plans_for(user))
    if ids != data.get('matches'):
        return Response(status=409)
    kind, pk = data.get('kind'), data.get('pk')
    if kind == 'ignore':
        s.reviewed_at = now()
        s.save(update_fields=['reviewed_at'])
    elif kind == 'separate' or (kind, pk) in [(k, i) for k, i, _ in choices]:
        attach(s, kind, pk, ids)
    else:
        return Response(status=400)
    return feed(user, True)


class ImportView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = target_user(request)
        limit = None if request.query_params.get('all') == '1' else 30
        owner = user == request.user and user.role == 'user'
        return feed(user, owner, limit)

    def post(self, request):
        user, data = request.user, request.data
        if user.role != 'user' or not isinstance(data, dict):
            return Response(status=403)
        try:
            if data.get('action') == 'sync':
                return sync(user)
            if type(data.get('id')) is int:
                return resolve(user, data)
        except (IntegrityError, ValueError):
            return Response(status=409)
        return Response(status=400)
