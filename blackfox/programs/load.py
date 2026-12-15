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

from datetime import timedelta

from django.shortcuts import get_object_or_404
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from coaching.access import target_user
from course.progress import local_today
from programs.access import day_date, visible_from
from programs.admin_api import CanManageProgram
from programs.models import (
    OwnWorkout, ProgramEnrollment, TrainingProgram, WorkoutLog,
)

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


def monday(day):
    return day - timedelta(days=day.weekday())


def planned_load(day):
    return (day.effort or EFFORT) * (day.minutes or MINUTES)


def done_load(log):
    day = log.day
    return (log.effort or day.effort or EFFORT) * (day.minutes or MINUTES)


def own_load(own):
    return (own.effort or EFFORT) * (own.minutes or MINUTES)


def sessions_of(user, today):
    """Every program workout the client has: (date, day, log or None)."""

    enrollments = (ProgramEnrollment.objects
                   .filter(user=user, left_on__isnull=True)
                   .select_related('program', 'program__schedule',
                                   'program__info')
                   .prefetch_related('program__days'))
    logs = {log.day_id: log for log in WorkoutLog.objects.filter(
        user=user).select_related('day')}
    rows = []
    for e in enrollments:
        start = visible_from(e)
        for day in e.program.days.all():
            on = day_date(e, day.day)
            if on >= start:
                rows.append((on, day, logs.get(day.pk)))
    rows.sort(key=lambda r: r[0])
    return rows


def tolerance(sessions):
    """'harder' / 'easier' / 'as_planned' from the last two answered
    workouts against their planned heaviness; None — nothing to judge."""

    answered = [(log.effort, day.effort) for _, day, log in sessions
                if log and log.effort and day.effort]
    last = answered[-2:]
    if not last:
        return None
    if len(last) == 2 and all(a - p >= HARDER for a, p in last):
        return {'state': 'harder', 'client': last[-1][0], 'plan': last[-1][1]}
    if len(last) == 2 and all(p - a >= HARDER for a, p in last):
        return {'state': 'easier', 'client': last[-1][0], 'plan': last[-1][1]}
    return {'state': 'as_planned', 'client': last[-1][0],
            'plan': last[-1][1]}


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


def load_of(user, today, whole=False):
    sessions = sessions_of(user, today)
    first, count = span_of(sessions, today, whole)
    own = list(OwnWorkout.objects.filter(
        user=user,
        done_on__gte=min(first, monday(today) - timedelta(weeks=WEEKS_BACK)),
        done_on__lte=max(first + timedelta(weeks=count),
                         today + timedelta(weeks=WEEKS_AHEAD))))

    weeks = []
    for i in range(count):
        start = first + timedelta(weeks=i)
        end = start + timedelta(days=6)
        mine = [s for s in sessions if start <= s[0] <= end]
        mine_own = [o for o in own if start <= o.done_on <= end]
        done = [s for s in mine if s[2]] + [o for o in mine_own if o.done]
        weeks.append({
            'start': start,
            'plan': sum(planned_load(day) for _, day, _ in mine),
            'fact': (sum(done_load(log) for _, _, log in mine if log)
                     + sum(own_load(o) for o in mine_own if o.done)
                     if start <= today else None),
            'planned': len(mine) + len(mine_own),
            'done': len(done),
            'effort': mean([log.effort for _, _, log in mine
                            if log and log.effort]
                           + [o.effort for o in mine_own
                              if o.done and o.effort]),
        })

    # «9 из 12 за 4 недели»: workouts whose day came, by weeks.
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

    # This week against the last: rolling 7 days, so Monday isn't «−90%».
    def fact_between(start, end):
        return (sum(done_load(log) for _, _, log in sessions
                    if log and start <= log.done_on <= end)
                + sum(own_load(o) for o in own
                      if o.done and start <= o.done_on <= end))

    week = fact_between(today - timedelta(days=6), today)
    last = fact_between(today - timedelta(days=13), today - timedelta(days=7))
    usual = fact_between(today - timedelta(days=34),
                         today - timedelta(days=7)) / 4
    change = round((week - last) / last * 100) if last else None

    alerts = []
    if usual and week > usual * SPIKE and change and change >= SPIKE_MIN_PCT:
        alerts.append({'kind': 'spike', 'pct': change})
    missed = 0
    for on, _, log in reversed([s for s in sessions if s[0] < today]):
        if log:
            break
        missed += 1
    if missed >= MISSED:
        alerts.append({'kind': 'missed', 'count': missed})

    return {
        'weeks': weeks,
        'has_program': bool(sessions),
        'done': sum(sum(w) for w in dots),
        'planned': sum(len(w) for w in dots),
        'dots': dots,
        'week_load': week,
        'last_load': last,
        'change': change,
        'tolerance': tolerance(sessions),
        'rated': any(log and log.effort for _, _, log in sessions)
        or any(o.effort for o in own),
        'alerts': alerts,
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
        return Response(load_of(
            user, local_today(user),
            whole=request.query_params.get('period') == 'all'))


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
