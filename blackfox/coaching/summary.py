"""GET /api/coach/summary/?days=30 — «Сводка» on the coach's «Клиенты»:
how their own clients go, as a whole and split into nutrition and
training. Built on the clients panel's rows, so the reasons and who counts
as whose are the same in both places.

A client on a plan and a program is in both parts."""

from datetime import timedelta

from django.utils import timezone

PERIODS = (7, 30, 90)
WEEK = 7
WEEKS = 12              # the chart
LAST_DAYS = 60          # «был(а) 14-12»
RHYTHM_DAYS = 14        # «в ритме»: this much of the plan in two weeks
RHYTHM_SHARE = 0.75
STALL_KG = 0.2          # the weight moved less — it stands
KEEP_KG = 0.5           # keeping the weight: this close counts as kept
ATTENTION_TOP = 5
TRAINING_KINDS = {'harder', 'spike', 'missed', 'runway'}
WAITING_KINDS = {'waiting', 'runway'}
EXACT = 0.1


def share(part, whole):
    return round(part / whole * 100) if whole else None


def name_of(user):
    return ' '.join(p for p in (user.first_name, user.last_name)
                    if p) or user.username


def food_days(ids, since, until):
    """{user id: {date: diary entry}} with food."""

    from training.models import FoodDiary

    days = {}
    for e in FoodDiary.objects.filter(user_id__in=ids, date__gte=since,
                                      date__lte=until, calories_actual__gt=0):
        days.setdefault(e.user_id, {})[e.date] = e
    return days


def workout_days(ids, since, until):
    """{user id: set(dates)} with a workout done: a program's or their own."""

    from programs.models import OwnWorkout, WorkoutLog

    days = {}
    for uid, d in WorkoutLog.objects.filter(
            user_id__in=ids, done_on__gte=since,
            done_on__lte=until).values_list('user_id', 'done_on'):
        days.setdefault(uid, set()).add(d)
    for uid, d in OwnWorkout.objects.filter(
            user_id__in=ids, done=True, done_on__gte=since,
            done_on__lte=until).values_list('user_id', 'done_on'):
        days.setdefault(uid, set()).add(d)
    return days


def active_share(ids, days_of, end):
    """% of `ids` with anything in the 7 days ending `end`."""

    start = end - timedelta(days=WEEK - 1)
    n = sum(1 for uid in ids
            if any(start <= d <= end for d in days_of.get(uid, ())))
    return share(n, len(ids)), n


def plan_done(sessions, ids, start, end):
    """(done, planned) program workouts whose day fell in [start, end]."""

    done = planned = 0
    for uid in ids:
        for on, _, log in sessions.get(uid, ()):
            if start <= on <= end:
                planned += 1
                done += bool(log)
    return done, planned


def food_block(ids, planned, projects, days, today, period):
    """Food days, the norm, protein, exact days, and the weight to the
    goal — of the clients on a plan."""

    from tgbot.digest import in_norm, weights_by_date
    from training.goals import GAIN, KEEP, goal_of

    def window(end):
        start = end - timedelta(days=period - 1)
        entries = [e for uid in planned for d, e in days.get(uid, {}).items()
                   if start <= d <= end]
        week = end - timedelta(days=WEEK - 1)
        per_week = [sum(1 for d in days.get(uid, {}) if week <= d <= end)
                    for uid in planned]
        return entries, (round(sum(per_week) / len(per_week), 1)
                         if per_week else None)

    entries, per_week = window(today)
    before, per_week_then = window(today - timedelta(days=period))

    def close(actual, target):
        return (target and actual is not None
                and abs(actual - target) <= target * EXACT)

    weight = {'toward': 0, 'stall': 0, 'away': 0}
    start = today - timedelta(days=period - 1)
    for uid in planned:
        project = projects[uid]
        w = weights_by_date(project.user, start, today)
        first = [v for d, v in w.items() if d < start + timedelta(days=WEEK)]
        last = [v for d, v in w.items() if d > today - timedelta(days=WEEK)]
        if not first or not last or period <= WEEK:
            continue
        move = sum(last) / len(last) - sum(first) / len(first)
        goal = goal_of(project)
        if goal == KEEP:
            weight['toward' if abs(move) <= KEEP_KG else 'away'] += 1
            continue
        if goal == GAIN:
            move = -move
        weight['toward' if move <= -STALL_KG else
               'away' if move >= STALL_KG else 'stall'] += 1
    return {
        'clients': len(ids),
        'planned': len(planned),
        'food_days': per_week,
        'food_days_prev': per_week_then,
        'norm': share(sum(1 for e in entries if in_norm(e)), len(entries)),
        'norm_prev': share(sum(1 for e in before if in_norm(e)),
                           len(before)),
        'protein': share(sum(1 for e in entries if e.protein_target
                             and e.protein_actual is not None
                             and e.protein_actual >= e.protein_target),
                         len(entries)),
        'exact': share(sum(1 for e in entries
                           if close(e.protein_actual, e.protein_target)
                           and close(e.fat_actual, e.fat_target)
                           and close(e.carbohydrate_actual,
                                     e.carbohydrate_target)), len(entries)),
        'over': share(sum(1 for e in entries if e.calories_target
                          and e.calories_actual > e.calories_target),
                      len(entries)),
        'weight': weight,
    }


def training_block(ids, sessions, today, period):
    from programs.load import HARDER
    from programs.models import LiftMax

    start = today - timedelta(days=period - 1)
    done, planned = plan_done(sessions, ids, start, today)
    then = start - timedelta(days=period)
    done_then, planned_then = plan_done(
        sessions, ids, then, start - timedelta(days=1))
    rhythm = 0
    for uid in ids:
        d, p = plan_done(sessions, [uid],
                         today - timedelta(days=RHYTHM_DAYS - 1), today)
        rhythm += bool(p) and d >= p * RHYTHM_SHARE

    def marks(since, until):
        out = {'easier': 0, 'as_planned': 0, 'harder': 0}
        for uid in ids:
            for _, day, log in sessions.get(uid, ()):
                if not (log and log.effort and day.effort
                        and since <= log.done_on <= until):
                    continue
                gap = log.effort - day.effort
                out['harder' if gap >= HARDER else
                    'easier' if -gap >= HARDER else 'as_planned'] += 1
        return out

    now = marks(start, today)
    before = marks(then, start - timedelta(days=1))
    maxes = LiftMax.objects.filter(user_id__in=ids, done_on__gte=start,
                                   done_on__lte=today)
    return {
        'clients': len(ids),
        'plan': share(done, planned),
        'plan_prev': share(done_then, planned_then),
        'rhythm': rhythm,
        'hard': share(now['harder'], sum(now.values())),
        'hard_prev': share(before['harder'], sum(before.values())),
        'marks': now,
        'maxes': maxes.count(),
        'maxes_clients': maxes.values('user_id').distinct().count(),
    }


def programs_block(ids, sessions, today):
    """Each program of the training clients: who's on it and how much of
    the last week's plan is done. Personal programs go together."""

    from programs.access import personal_of

    start = today - timedelta(days=WEEK - 1)
    rows = {}
    for uid in ids:
        seen = set()
        for on, day, log in sessions.get(uid, ()):
            program = day.program
            key = ('personal' if personal_of(program) is not None
                   else program.slug)
            row = rows.setdefault(key, {
                'title': ('Личные программы' if key == 'personal'
                          else program.title),
                'personal': key == 'personal', 'clients': 0,
                'done': 0, 'planned': 0})
            if key not in seen:
                seen.add(key)
                row['clients'] += 1
            if start <= on <= today:
                row['planned'] += 1
                row['done'] += bool(log)
    out = sorted(rows.values(), key=lambda r: (r['personal'], -r['clients']))
    for r in out:
        r['percent'] = share(r['done'], r['planned'])
    return out


def weeks_block(food_ids, train_ids, joined, today):
    monday = today - timedelta(days=today.weekday())
    first = monday - timedelta(weeks=WEEKS - 1)
    fed = food_days(food_ids, first, today)
    trained = workout_days(train_ids, first, today)
    rows = []
    for i in range(WEEKS):
        start = first + timedelta(weeks=i)
        end = start + timedelta(days=WEEK - 1)

        def hit(days_of, uid):
            return any(start <= d <= end for d in days_of.get(uid, ()))

        food = {u for u in food_ids if hit(fed, u)}
        train = {u for u in train_ids if hit(trained, u)}
        rows.append({
            'start': start,
            'food': len(food), 'training': len(train),
            'all': len(food | train),
            'new': sum(1 for d in joined.values() if start <= d <= end),
            'new_food': sum(1 for u, d in joined.items()
                            if u in food_ids and start <= d <= end),
            'new_training': sum(1 for u, d in joined.items()
                                if u in train_ids and start <= d <= end),
        })
    return rows


def replies_block(coach, ids, today):
    from coaching.models import DayComment

    week_ago = today - timedelta(days=WEEK - 1)
    comments = DayComment.objects.filter(coach=coach, client_id__in=ids,
                                         date__gte=week_ago)
    by_day = {}
    for d in comments.values_list('date', flat=True):
        by_day[d] = by_day.get(d, 0) + 1
    return {
        'days': [by_day.get(week_ago + timedelta(days=i), 0)
                 for i in range(WEEK)],
        'total': comments.count(),
        'clients': comments.values('client_id').distinct().count(),
        'of': len(ids),
    }


def summary(viewer, period=30, now=None):
    from coaching.models import DayComment
    from coaching.panel import panel_rows
    from programs.load import focus, sessions_by_user
    from programs.models import ProgramEnrollment
    from training.models import Project
    from users.analytics import retention

    now = now or timezone.now()
    today = timezone.localdate(now)
    rows = [r for r in panel_rows(viewer, now) if r['is_active']]
    by_id = {r['id']: r for r in rows}
    food_ids = {r['id'] for r in rows if r['food'] is not None}
    enrolled = set(ProgramEnrollment.objects.filter(
        user_id__in=by_id, left_on__isnull=True).values_list(
        'user_id', flat=True))
    train_ids = {r['id'] for r in rows if r['personal'] is not None} | (
        enrolled & set(by_id))
    ids = food_ids | train_ids
    projects = {p.user_id: p for p in Project.objects.select_related(
        'user').filter(user_id__in=food_ids)}
    planned = [u for u in food_ids if u in projects]
    sessions = sessions_by_user(train_ids, today)

    since = today - timedelta(days=2 * period + WEEK)
    fed = food_days(ids, since, today)
    trained = workout_days(ids, since, today)
    either = {u: set(fed.get(u, {})) | trained.get(u, set()) for u in ids}

    def pulse(group, days_of):
        group = list(group)
        now_pct, n = active_share(group, days_of, today)
        then, _ = active_share(group, days_of, today - timedelta(days=period))
        return {'percent': now_pct, 'previous': then, 'active': n,
                'of': len(group)}

    joined = joined_of(ids, projects)
    users = list(_users(ids))
    period_start = today - timedelta(days=period - 1)

    answered = set(DayComment.objects.filter(
        coach=viewer, client_id__in=ids,
        created_at__gte=now - timedelta(hours=24)).values_list(
        'client_id', flat=True))
    last = {}
    for uid in ids:
        recent = [d for d in either.get(uid, ()) if d <= today]
        last[uid] = max(recent) if recent else None
    for uid in ids - set(k for k, v in last.items() if v):
        found = _last_active(uid, today)
        last[uid] = found

    attention, waiting = attention_of(rows, last, answered)
    personal = {r['id'] for r in rows if r['personal'] is not None}
    from programs.access import personal_of

    ready = {u for u in train_ids
             if any(personal_of(day.program) is None
                    for _, day, _ in sessions.get(u, ()))}
    runway_waiting = sum(1 for w in waiting if w['kind'] == 'program')
    retention_now = retention(users, 30, today, period)['percent']
    retention_then = retention(users, 30, today - timedelta(days=period),
                               period)['percent']
    return {
        'period_days': period,
        'counts': {
            'total': len(ids),
            'new': sum(1 for d in joined.values() if d >= period_start),
            'both': len(food_ids & train_ids),
            'food_only': len(food_ids - train_ids),
            'training_only': len(train_ids - food_ids),
            'food': len(food_ids),
            'food_planned': len(planned),
            'food_waiting': len(food_ids) - len(planned),
            'fatsecret': sum(1 for u in food_ids
                             if by_id[u]['food']['source'] == 'fatsecret'),
            'training': len(train_ids),
            'ready': len(ready - personal),
            'personal': len(personal),
            'program_waiting': runway_waiting,
        },
        'pulse': {
            'all': pulse(ids, either),
            'food': pulse(planned, {u: set(d) for u, d in fed.items()}),
            'training': pulse(train_ids, trained),
        },
        'retention_30': {'percent': retention_now,
                         'previous': retention_then},
        'food': food_block(food_ids, planned, projects, fed, today, period),
        'training': training_block(
            train_ids, {u: focus(v, viewer) for u, v in sessions.items()},
            today, period),
        'programs': programs_block(train_ids, sessions, today),
        'attention': sorted(attention, key=lambda a: -a['severity']),
        # A plan first: a client without one has nothing to follow yet.
        'waiting': sorted(waiting, key=lambda w: w['kind'] != 'plan'),
        'weeks': weeks_block(food_ids, train_ids, joined, today),
        'replies': replies_block(viewer, ids, today),
    }


def attention_of(rows, last, answered):
    """Who needs a word — the first reason of each part — and who waits
    for a plan or a program."""

    attention = []
    waiting = []
    for r in rows:
        for x in r['reasons']:
            if x['kind'] in WAITING_KINDS:
                at = r['joined_at']
                waiting.append({
                    'username': r['username'],
                    'name': name_of_row(r),
                    'kind': 'program' if x['kind'] == 'runway' else 'plan',
                    'text': x['text'],
                    'since': at,
                })
        if not r['reasons']:
            continue
        food = [x for x in r['reasons'] if x['kind'] not in TRAINING_KINDS]
        train = [x for x in r['reasons'] if x['kind'] in TRAINING_KINDS]
        attention.append({
            'username': r['username'],
            'name': name_of_row(r),
            'gender': r['gender'],
            'food': food[0]['text'] if food else None,
            'training': train[0]['text'] if train else None,
            'severity': sum(x['severity'] for x in r['reasons']),
            'last': last.get(r['id']),
            'answered': r['id'] in answered,
        })

    return attention, waiting


def joined_of(ids, projects):
    """When each joined: the coach's link, else the plan's start, else
    the sign-up."""

    from coaching.models import CoachClient

    joined = {}
    for uid, at in CoachClient.objects.filter(
            client_id__in=ids).values_list('client_id', 'joined_at'):
        if at:
            joined[uid] = timezone.localdate(at)
    for uid in ids - set(joined):
        p = projects.get(uid)
        joined[uid] = p.start_date if p else timezone.localdate(
            by_id_user_joined(uid))
    return joined


def name_of_row(row):
    return ' '.join(p for p in (row['first_name'], row['last_name'])
                    if p) or row['username']


def _users(ids):
    from django.contrib.auth import get_user_model

    return get_user_model().objects.filter(pk__in=ids)


def by_id_user_joined(uid):
    from django.contrib.auth import get_user_model

    return get_user_model().objects.get(pk=uid).date_joined


def _last_active(uid, today):
    found = food_days([uid], today - timedelta(days=LAST_DAYS), today)
    worked = workout_days([uid], today - timedelta(days=LAST_DAYS), today)
    days = set(found.get(uid, {})) | worked.get(uid, set())
    return max(days) if days else None
