"""Client-initiated WHOOP v2 import, with conservative diary matching."""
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
    from programs.access import personal_of

    today = local_today(user)
    for date, day, log in sessions_of(user, today):
        personal = personal_of(day.program)
        if personal and personal.expired(today):
            continue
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
    ids['plans'] = sorted(d.pk for d in plans.get(date, []))
    ids['done'] = sorted(i for k, i, _ in choices if k == 'own')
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
    return confirm(s.user, s.pk, separate=True, reviewed_ids={
        k: ids[k] for k in ('own', 'logs', 'devices')})


@transaction.atomic
def store(user, rows):
    # A provider observation is never proof of a completed plan.
    client(user)
    for row in rows:
        ingest(user, 'whoop', row)


def reading(s):
    date = day_of(s)
    return dict(id=s.pk, date=date, start=s.started, minutes=minutes(s),
                time=s.started.astimezone(s.user._device_zone).strftime(
                    '%H:%M'), source=s.source, revision=s.reviewed_at,
                title=s.get_kind_display(), metrics=s.metrics)


def review_data(s, plans):
    choices, ids = options(s, plans)
    return dict(reading(s), choices=choices, matches=ids)


def feed(user, owner, limit=30, lazy=True):
    link = owner and WhoopLink.objects.filter(
        user=user, member__isnull=False).exists()
    qs = DeviceSession.objects.filter(user=user).select_related(
        'log__day', 'own').order_by('-started', '-pk')
    pending = []
    if owner:
        plans = None if lazy else plans_for(user)
        for s in qs.filter(reviewed_at=None):
            s.user = user
            pending.append(reading(s) if lazy else review_data(s, plans))
    entries = []
    matched = qs.exclude(log=None, own=None).exclude(reviewed_at=None)
    for s in matched[:limit]:
        s.user = user
        title = s.log.day.title if s.log else s.own.label
        entries.append(dict(reading(s), target=title))
    return Response(dict(connected=bool(link), pending=pending,
                         entries=entries, total=matched.count()))


def linked_readings(user, field, ids):
    result = {}
    rows = DeviceSession.objects.filter(
        user=user, reviewed_at__isnull=False,
        **{field + '__in': ids}).order_by('source', 'pk')
    for s in rows:
        s.user = user
        result.setdefault(getattr(s, field + '_id'), []).append(reading(s))
    return result


@transaction.atomic
def sync(user, lazy=False):
    link = WhoopLink.objects.select_for_update().filter(
        user=user, member__isnull=False).first()
    if not link or not whoop.enabled():
        return Response(status=403)
    if not providers.selected(providers.choices(user), 'workouts'):
        return feed(user, True, lazy=lazy)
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
    return feed(user, True, lazy=lazy)


@transaction.atomic
def resolve(user, data, lazy=False):
    client(user)
    s = DeviceSession.objects.select_for_update().filter(
        pk=data['id'], user=user).first()
    if not s:
        return Response(status=409)
    if data.get('kind') == 'unlink':
        if not (s.log_id or s.own_id) or not s.reviewed_at:
            return Response(status=409)
        from rest_framework.fields import DateTimeField
        revision = DateTimeField().run_validation(data.get('revision'))
        if revision != s.reviewed_at:
            return Response(status=409)
        s.log = s.own = s.reviewed_at = None
        s.save(update_fields=['log', 'own', 'reviewed_at'])
        return feed(user, True, lazy=lazy)
    if s.reviewed_at:
        return Response(status=409)
    choices, ids = options(s, plans_for(user))
    if ids != data.get('matches'):
        return Response(status=409)
    kind, pk = data.get('kind'), data.get('pk')
    if kind == 'ignore':
        s.reviewed_at = now()
        s.save(update_fields=['reviewed_at'])
    elif allowed(kind, pk, choices):
        attach(s, kind, pk, ids)
    else:
        return Response(status=400)
    return feed(user, True, lazy=lazy)


def allowed(kind, pk, choices):
    if kind == 'separate':
        return True
    return type(pk) is int and (kind, pk) in [
        (k, i) for k, i, _ in choices]


class ImportView(APIView):
    lazy = False
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = target_user(request)
        limit = None if request.query_params.get('all') == '1' else 30
        owner = user == request.user and user.role == 'user'
        session = request.query_params.get('session')
        if session is not None:
            if not owner or not session.isdecimal() or len(session) > 18:
                return Response(status=403)
            row = DeviceSession.objects.filter(
                user=user, pk=int(session), reviewed_at=None).first()
            if not row:
                return Response(status=409)
            return Response(review_data(row, plans_for(user)))
        return feed(user, owner, limit, self.lazy)

    def post(self, request):
        user, data = request.user, request.data
        if user.role != 'user' or not isinstance(data, dict):
            return Response(status=403)
        try:
            if data.get('action') == 'sync':
                return sync(user, self.lazy)
            if type(data.get('id')) is int:
                return resolve(user, data, self.lazy)
        except (IntegrityError, ValueError):
            return Response(status=409)
        return Response(status=400)
