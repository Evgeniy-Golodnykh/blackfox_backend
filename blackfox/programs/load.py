"""Training load — for the coach's client page and the «Нагрузка» chart.

A workout's load is how hard it felt (1–10, the client's answer after
«Выполнено») times its minutes: the session-RPE method (Foster). Where
the client didn't answer, the coach's planned heaviness stands in; where
the day has no heaviness or minutes, a middle value does. The plan is
the same product over the days ahead, with the coach's heaviness.

Only signals reach the coach: how many workouts were done, this week's
load against the last, whether the client finds them harder or easier
than planned, and a warning when the load jumps or workouts are missed.
"""

from collections import Counter
from copy import copy
from datetime import timedelta

from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from coaching.access import target_user
from course.progress import local_today
from programs.access import (
    day_date, has_paid, is_free, is_once, personal_of, trial_end,
    visible_from,
)
from programs.admin_api import CanManageProgram
from programs.models import (
    OwnWorkout, ProgramEnrollment, TrainingProgram, WorkoutLog, WorkoutSkip,
)

LEGACY = object()
EFFORT = 6  # «нормально» when nothing is known
MINUTES = 60
WEEKS_BACK = 8
WEEKS_AHEAD = 4
WHOLE_MAX = 26  # «Программа»: half a year of weeks at most
WINDOW_WEEKS = 4  # «9 из 12 за 4 недели»
SPIKE = 1.3  # this week over the usual (acute:chronic)
SPIKE_MIN_PCT = 25
HARDER = 2  # client's answer this far from the plan, twice in a row
MISSED = 2
FRESH_DAYS = 21  # older than that isn't news to the coach


def monday(day):
    return day - timedelta(days=day.weekday())


def planned_load(day):
    return (day.effort or EFFORT) * (day.minutes or MINUTES)


def done_load(log):
    day = log.day
    return (log.effort or day.effort or EFFORT) * (
        log.actual_minutes or day.minutes or MINUTES)


def own_load(own):
    return (own.effort or EFFORT) * (own.minutes or MINUTES)


def in_reach(enrollment, on, today):
    """Whether the client could do the workout of that date: a day behind
    the paywall, or after the coach paused or closed the program, is
    neither planned nor missed."""

    program = enrollment.program
    personal = personal_of(program)
    if personal is not None:
        if (personal.auto_close and personal.access_until
                and on > personal.access_until):
            return False
        if personal.status == personal.Status.CLOSED:
            return False
        if personal.status == personal.Status.PAUSED:
            return bool(personal.paused_on and on < personal.paused_on)
        return True
    if on <= trial_end(enrollment) or is_free(program):
        return True
    if on > today:  # ahead: as long as the access goes on today
        return (today <= trial_end(enrollment)
                or has_paid(enrollment, today))
    if not enrollment.paid_until:
        return False
    return is_once(program) or on <= enrollment.paid_until


def sessions_by_user(ids, today):
    """{user id: [(date, day, log or None)]} — every program workout
    within the client's reach, by date; the done ones always."""

    enrollments = (ProgramEnrollment.objects
                   .filter(user_id__in=ids, left_on__isnull=True)
                   .select_related('program', 'program__schedule',
                                   'program__info', 'program__price',
                                   'program__personal')
                   .prefetch_related('program__days'))
    logs = {(log.user_id, log.day_id): log
            for log in WorkoutLog.objects.filter(
                user_id__in=ids, done_on__lte=today).select_related('day')}
    skips = set(WorkoutSkip.objects.filter(
        user_id__in=ids).values_list('user_id', 'day_id'))
    rows = {pk: [] for pk in ids}
    for e in enrollments:
        start = visible_from(e)
        for day in e.program.days.all():
            on = day_date(e, day.day)
            log = logs.get((e.user_id, day.pk))
            if on >= start and (log or in_reach(e, on, today)):
                # The prefetched program: titles without more queries.
                day = copy(day)
                day.reported_skip = (e.user_id, day.pk) in skips
                day.program = e.program
                rows[e.user_id].append((on, day, log))
    for mine in rows.values():
        mine.sort(key=lambda r: r[0])
    return rows


def primary(sessions, viewer):
    """Only an active assignment by this coach is a default plan."""
    for _, day, _ in sessions:
        personal = personal_of(day.program)
        if (personal and personal.status == 'active'
                and personal.coach_id == getattr(viewer, 'pk', None)):
            return day.program.slug
    return None


def focus(sessions, viewer):
    slug = primary(sessions, viewer)
    if slug is None:
        if any(personal_of(d.program) for _, d, _ in sessions):
            return []
        ids = {d.program_id for _, d, _ in sessions}
        return sessions if len(ids) == 1 else []
    return [s for s in sessions if s[1].program.slug == slug]


def actual(user, today):
    logs = WorkoutLog.objects.filter(
        user=user, done_on__lte=today).select_related(
            'day__program__info').order_by('done_on', 'pk')
    return [(log.done_on, log.day, log) for log in logs]


def scopes(request, user, today):
    from rest_framework.exceptions import NotFound

    rows = sessions_of(user, today)
    programs = {d.program.slug: d.program.title for _, d, _ in rows}
    slug = request.query_params.get('program')
    mode = request.query_params.get('scope')
    if mode == 'own' and not slug:
        return [], None, programs
    if mode == 'coach' and not slug:
        slug = primary(rows, request.user)
    if slug and slug not in programs:
        raise NotFound('Программа недоступна')
    if not slug and not mode and len(programs) <= 1:
        return rows, LEGACY, programs
    if not slug:
        return actual(user, today), None, programs
    return [r for r in rows if r[1].program.slug == slug], slug, programs


def sessions_of(user, today):
    return sessions_by_user([user.pk], today)[user.pk]


def tolerance(sessions, today):
    """'harder' / 'easier' / 'as_planned' from the last two answered
    workouts of the last weeks against their planned heaviness; None —
    nothing to judge."""

    since = today - timedelta(days=FRESH_DAYS)
    answered = [(log.effort, day.effort) for on, day, log in sessions
                if on >= since and log and log.effort and day.effort]
    last = answered[-2:]
    if not last:
        return None
    if len(last) == 2 and all(a - p >= HARDER for a, p in last):
        return {'state': 'harder', 'client': last[-1][0], 'plan': last[-1][1]}
    if len(last) == 2 and all(p - a >= HARDER for a, p in last):
        return {'state': 'easier', 'client': last[-1][0], 'plan': last[-1][1]}
    return {'state': 'as_planned', 'client': last[-1][0],
            'plan': last[-1][1]}


def signals(sessions, own, today, skipped=()):
    """This week against the last (rolling 7 days, so Monday isn't
    «−90%»), how the client takes it, and what needs the coach's eye."""

    def fact_between(start, end):
        return (sum(done_load(log) for _, _, log in sessions
                    if log and start <= log.done_on <= end)
                + sum(own_load(o) for o in own
                      if o.done and start <= o.done_on <= end))

    week = fact_between(today - timedelta(days=6), today)
    last = fact_between(today - timedelta(days=13), today - timedelta(days=7))
    # The usual week: of the four before this one, those since the client
    # began. A newcomer has none to compare with — no jump to warn about.
    before = [fact_between(today - timedelta(days=7 * n + 6),
                           today - timedelta(days=7 * n))
              for n in range(1, 5)]
    while before and not before[-1]:
        before.pop()
    usual = sum(before) / len(before) if len(before) >= 2 else None
    change = round((week - last) / last * 100) if last else None

    alerts = []
    if usual and week > usual * SPIKE and change and change >= SPIKE_MIN_PCT:
        alerts.append({'kind': 'spike', 'pct': change})
    missed = 0
    since = today - timedelta(days=FRESH_DAYS)
    for _, day, log in reversed([s for s in sessions
                                 if since <= s[0] < today]):
        if log or day.pk in skipped or getattr(day, 'reported_skip', False):
            break
        missed += 1
    if missed >= MISSED:
        alerts.append({'kind': 'missed', 'count': missed})
    return {'week': week, 'last': last, 'change': change, 'alerts': alerts,
            'tolerance': tolerance(sessions, today)}


def dots_of(sessions, own, today):
    """«9 из 12 за 4 недели»: workouts whose day came, by weeks."""

    since = monday(today) - timedelta(weeks=WINDOW_WEEKS - 1)
    dots = []
    for i in range(WINDOW_WEEKS):
        start = since + timedelta(weeks=i)
        end = min(start + timedelta(days=6), today)
        week = sorted(
            [(on, bool(log)) for on, _, log in sessions
             if start <= on <= end]
            + [(o.done_on, o.done) for o in own if start <= o.done_on <= end],
            key=lambda r: r[0])
        dots.append([done for _, done in week])
    return dots


def own_by_user(ids, today):
    """{user id: own workouts} of the weeks the signals look at."""

    rows = {pk: [] for pk in ids}
    for own in OwnWorkout.objects.filter(
            user_id__in=ids, done_on__lte=today,
            done_on__gte=today - timedelta(weeks=WEEKS_BACK)):
        rows[own.user_id].append(own)
    return rows


def summaries(ids, today, viewer=None):
    """{user id: {programs, done, planned}} for the coach's list — None
    for a client who neither takes a program nor trains on their own."""

    ids = list(ids)
    sessions = sessions_by_user(ids, today)
    rows = {}
    for pk in ids:
        mine = focus(sessions[pk], viewer)
        dots = dots_of(mine, [], today)
        programs = []
        for _, day, _ in mine:
            if day.program.title not in programs:
                programs.append(day.program.title)
        planned = sum(len(w) for w in dots)
        rows[pk] = ({'programs': programs, 'planned': planned,
                     'done': sum(sum(w) for w in dots)}
                    if programs or planned else None)
    return rows


def week_rows(user, start, today, selection):
    """One week's workouts for the coach: what was planned, how it went,
    the client's result and words."""

    sessions, slug, _ = selection
    end = start + timedelta(days=6)
    skips = dict(WorkoutSkip.objects.filter(user=user).values_list(
        'day_id', 'reason'))
    rows = [{
        'date': on,
        'kind': 'program',
        'program': day.program.title,
        'title': day.title,
        'plan': day.effort,
        'minutes': day.minutes,
        'actual_minutes': log.actual_minutes if log else None,
        'skip_reason': skips.get(day.pk) if not log else None,
        'done': bool(log),
        'effort': log.effort if log else None,
        'result': log.result if log else '',
        'note': log.note if log else '',
    } for on, day, log in sessions if start <= on <= end]
    if slug and slug != LEGACY:
        return rows
    rows += [{
        'date': own.done_on,
        'kind': 'own',
        'program': '',
        'title': own.label,
        'plan': None,
        'minutes': own.minutes,
        'done': own.done and own.done_on <= today,
        'effort': own.effort,
        'result': own.result,
        'note': own.note,
    } for own in OwnWorkout.objects.filter(
        user=user, done_on__gte=start, done_on__lte=end)]
    if not slug:
        rows = [r for r in rows if r['done'] and r['date'] <= today]
    rows.sort(key=lambda r: r['date'])
    return rows


def span_of(sessions, today, whole):
    """(the first Monday, how many weeks): eight back and four ahead, or
    from the program's first week to its last."""

    if not whole or not sessions:
        return (monday(today) - timedelta(weeks=WEEKS_BACK - 1),
                WEEKS_BACK + WEEKS_AHEAD)
    last = max(monday(sessions[-1][0]), monday(today))
    first = min(monday(sessions[0][0]), monday(today))
    count = (last - first).days // 7 + 1
    if count > WHOLE_MAX:
        # Too long to show: this week stays in, with what's around it.
        first = max(first, monday(today) - timedelta(weeks=WHOLE_MAX // 2))
        count = min((last - first).days // 7 + 1, WHOLE_MAX)
    return first, count


def week_quality(sessions, own, today, skipped):
    """Only scheduled program days count towards program completion."""
    logged = [(day, log) for _, day, log in sessions if log]
    extra = [o for o in own if o.done]
    missed = [day for _, day, log in sessions if not log and day.pk in skipped]
    missing = [on for on, day, log in sessions
               if not log and day.pk not in skipped]
    missing.extend(o.done_on for o in own if not o.done)
    rated = sum(bool(log.effort) for _, log in logged)
    rated += sum(bool(o.effort) for o in extra)
    planned = sum(bool(day.effort) and not log.effort
                  for day, log in logged)
    return {
        'assigned': len(sessions),
        'skipped': len(missed),
        'completed': len(logged),
        'own_done': len(extra),
        'unreported': sum(on < today for on in missing),
        'pending': sum(on >= today for on in missing),
        'rated': rated,
        'plan_effort': planned,
        'default_effort': len(logged) + len(extra) - rated - planned,
        'reported_minutes': (sum(o.minutes or 0 for o in extra)
                             + sum(log.actual_minutes or 0
                                   for _, log in logged)),
        'plan_minutes': sum(day.minutes or 0 for day, log in logged
                            if not log.actual_minutes),
        'default_minutes': MINUTES * (
            sum(not (log.actual_minutes or day.minutes)
                for day, log in logged)
            + sum(not o.minutes for o in extra)),
    }


def load_of(user, today, selection, whole=False):
    sessions, slug, programs = selection
    general = slug is None
    scoped = slug not in (None, LEGACY)
    skipped = set(WorkoutSkip.objects.filter(user=user).values_list(
        'day_id', flat=True))
    first, count = span_of(sessions, today, whole)
    own = list(OwnWorkout.objects.filter(
        user=user,
        done_on__gte=min(first, monday(today) - timedelta(weeks=WEEKS_BACK)),
        done_on__lte=max(first + timedelta(weeks=count),
                         today + timedelta(weeks=WEEKS_AHEAD))))

    # A future mark cannot contribute to completed work, even in
    # legacy mode. Keep the scheduled session visible as a plan.
    for o in own:
        if o.done_on > today:
            o.done = False
    if general:
        own = [o for o in own if o.done]
    if scoped:
        own = []

    weeks = []
    for i in range(count):
        start = first + timedelta(weeks=i)
        end = start + timedelta(days=6)
        mine = [s for s in sessions if start <= s[0] <= end]
        mine_own = [o for o in own if start <= o.done_on <= end]
        done = [s for s in mine if s[2]] + [o for o in mine_own if o.done]
        weeks.append({
            'start': start,
            'plan': 0 if general else sum(planned_load(d) for _, d, _ in mine),
            'fact': (sum(done_load(log) for _, _, log in mine if log)
                     + sum(own_load(o) for o in mine_own if o.done)
                     if start <= today else None),
            'planned': len(mine) + len(mine_own),
            'done': len(done),
            'quality': week_quality(mine, mine_own, today, skipped),
            'effort': mean([log.effort for _, _, log in mine
                            if log and log.effort]
                           + [o.effort for o in mine_own
                              if o.done and o.effort]),
        })

        if general:
            from programs.history import SPORTS

            types = Counter(o.kind for o in mine_own)
            for _, d, _ in mine:
                sport = getattr(getattr(d.program, 'info', None), 'sport', '')
                kind = SPORTS.get(sport or d.program.slug, 'other')
                types[kind] += 1
            labels = dict(OwnWorkout.Kind.choices)
            counts = Counter(d.program.slug for _, d, _ in mine)
            weeks[-1]['by_program'] = dict(counts)
            weeks[-1]['sports'] = [
                {'name': labels.get(k, 'Другое'), 'count': v}
                for k, v in types.most_common()]
            weeks[-1]['planned'] = 0
            weeks[-1]['quality']['assigned'] = 0

    dots = dots_of(sessions, own, today)
    now = signals(sessions, own, today, skipped)
    if general:
        now['tolerance'] = None
        now['alerts'] = [a for a in now['alerts'] if a['kind'] == 'spike']
    return {
        'programs': [{'slug': k, 'title': v} for k, v in programs.items()],
        'selected': slug if scoped else None,
        'weeks': weeks,
        'has_program': bool(slug and sessions),
        'done': sum(sum(w) for w in dots),
        'planned': 0 if general else sum(len(w) for w in dots),
        'dots': dots,
        'week_load': now['week'],
        'last_load': now['last'],
        'change': now['change'],
        'tolerance': now['tolerance'],
        'rated': any(log and log.effort for _, _, log in sessions)
        or any(o.effort for o in own),
        'alerts': now['alerts'],
    }


def mean(values):
    return round(sum(values) / len(values), 1) if values else None


class LoadView(APIView):
    """GET /api/training/load/?user=<username> — the load by weeks (eight
    back, four ahead; ?period=all — the whole program) and the signals; a
    coach sees their client's."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        user = target_user(request)
        today = local_today(user)
        selection = scopes(request, user, today)
        data = load_of(user, today, selection=selection,
                       whole=request.query_params.get('period') == 'all')
        if request.query_params.get('progress') == '1':
            from programs.progress import progress
            data['progress'] = progress(
                user, today, data['selected'],
                own_only=request.query_params.get('scope') == 'own')
        return Response(data)


class LoadWeekView(APIView):
    """GET /api/training/load/week/?start=<YYYY-MM-DD>&user=<username> —
    the workouts of the week that date is in."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        user = target_user(request)
        day = parse_date(request.query_params.get('start', ''))
        if day is None:
            return Response({'detail': 'Укажите неделю: start=ГГГГ-ММ-ДД.'},
                            status=status.HTTP_400_BAD_REQUEST)
        today = local_today(user)
        return Response(week_rows(user, monday(day), today,
                                  scopes(request, user, today)))


def program_insights(program, today):
    """For a shop program: in which week clients stop (of those whose
    week came, how many trained in it) and its hardest days."""

    enrollments = list(ProgramEnrollment.objects.filter(program=program)
                       .select_related('program', 'program__schedule',
                                       'program__info'))
    days = list(program.days.all())
    logs = {}
    for log in WorkoutLog.objects.filter(day__program=program):
        logs.setdefault(log.user_id, {})[log.day_id] = log
    if not days:
        return {'weeks': [], 'drop': None, 'hardest': []}

    weeks = by_week(days, enrollments, logs, today)
    return {'weeks': weeks, 'drop': drop_of(weeks),
            'hardest': hardest_of(days, enrollments, logs, today)}


def by_week(days, enrollments, logs, today):
    last_week = (days[-1].day - 1) // 7 + 1
    weeks = []
    for n in range(1, last_week + 1):
        week_days = [d for d in days if (d.day - 1) // 7 + 1 == n]
        came = active = 0
        for e in enrollments:
            if not week_days or day_date(e, week_days[0].day) > today:
                continue
            if e.left_on and e.left_on < day_date(e, week_days[0].day):
                continue
            came += 1
            mine = logs.get(e.user_id, {})
            active += any(d.pk in mine for d in week_days)
        weeks.append({'week': n, 'came': came, 'active': active})
    return weeks


def drop_of(weeks):
    drop = None
    for prev, cur in zip(weeks, weeks[1:]):
        if prev['came'] < 3 or not prev['active'] or not cur['came']:
            continue
        before = prev['active'] / prev['came']
        after = cur['active'] / cur['came']
        fall = round((before - after) * 100)
        if fall >= 20 and (drop is None or fall > drop['pct']):
            drop = {'week': cur['week'], 'pct': fall}
    return drop


def hardest_of(days, enrollments, logs, today):
    hardest = []
    for d in days:
        came = sum(1 for e in enrollments if day_date(e, d.day) <= today)
        done = [m[d.pk] for m in logs.values() if d.pk in m]
        rated = [log.effort for log in done if log.effort]
        if came < 3 or len(rated) < 3:
            continue
        hard = round(sum(1 for r in rated if r >= 9) / len(rated) * 100)
        skip = round(max(0, came - len(done)) / came * 100)
        if hard >= 30:
            hardest.append({'day': d.day, 'title': d.title, 'hard': hard,
                            'skip': skip})
    hardest.sort(key=lambda r: (r['hard'], r['skip']), reverse=True)
    return hardest[:2]


class ProgramInsightsView(APIView):
    """GET /api/admin/programs/<slug>/insights/ — «Где бросают» and «Самые
    тяжёлые дни», for those who lead the program."""

    permission_classes = (IsAuthenticated, CanManageProgram)

    def get(self, request, slug):
        program = get_object_or_404(TrainingProgram, slug=slug)
        return Response(program_insights(program, local_today(request.user)))
