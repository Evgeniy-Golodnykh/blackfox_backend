"""The numbers of a client's recap for a period: weight, days in the
norm, the best streak, protein and workouts. Only what was logged counts;
a part with nothing to show is None, and the app leaves its slide out."""

from collections import defaultdict
from datetime import timedelta
from math import ceil

from django.contrib.auth import get_user_model
from django.core.cache import cache

from recap.periods import MONTHS, period_of, title
from tgbot.digest import has_food, in_norm, weights_by_date
from training.models import FoodDiary, Project

User = get_user_model()

# Days in the diary a period needs for a recap.
MIN_LOGGED = {'month': 10, 'quarter': 20, 'half': 30, 'year': 30}
# Weigh-ins the weight slide needs, and how many make «the start» and
# «the end» (their average: one morning is too noisy).
MIN_WEIGHTS = 4
EDGE_WEIGHTS = 3
# «Near» the norm: calories up to 10% over, protein at least 85%.
NEAR_CALORIES = 1.1
NEAR_PROTEIN = 0.85
# The streak's place among clients only when there are this many.
MIN_PEERS = 30
PEERS_CACHE = 6 * 60 * 60


def near_norm(entry):
    calories_ok = (not entry.calories_target
                   or entry.calories_actual
                   <= entry.calories_target * NEAR_CALORIES)
    protein_ok = (not entry.protein_target
                  or entry.protein_actual
                  >= entry.protein_target * NEAR_PROTEIN)
    return calories_ok and protein_ok


def logged_days(user, start, end):
    return [e for e in FoodDiary.objects.filter(
        user=user, date__gte=start, date__lte=end).order_by('date')
        if has_food(e)]


def best_streak(entries):
    """(length, first day, last day) of the longest run of days in the
    norm, or (0, None, None)."""

    best = (0, None, None)
    run, first, previous = 0, None, None
    for entry in entries:
        if not in_norm(entry):
            run, previous = 0, None
            continue
        if previous is not None and entry.date == previous + timedelta(1):
            run += 1
        else:
            run, first = 1, entry.date
        previous = entry.date
        if run > best[0]:
            best = (run, first, entry.date)
    return best


def goal_of(user):
    project = Project.objects.filter(user=user).first()
    if not project or not project.target_weight or not project.start_weight:
        return 'keep'
    if project.target_weight < project.start_weight:
        return 'lose'
    if project.target_weight > project.start_weight:
        return 'gain'
    return 'keep'


def bucket_of(kind, day):
    """Weeks for a month, months for longer periods: (key, label)."""

    if kind == 'month':
        monday = day - timedelta(days=day.weekday())
        return monday, f'неделя с {monday.day}'
    return (day.year, day.month), MONTHS[day.month - 1]


def weight_part(user, kind, start, end, goal):
    weights = sorted(weights_by_date(user, start, end).items())
    if len(weights) < MIN_WEIGHTS:
        return None
    values = [w for _, w in weights]
    first = sum(values[:EDGE_WEIGHTS]) / EDGE_WEIGHTS
    last = sum(values[-EDGE_WEIGHTS:]) / EDGE_WEIGHTS
    buckets = defaultdict(list)
    labels = {}
    for day, weight in weights:
        key, label = bucket_of(kind, day)
        buckets[key].append(weight)
        labels[key] = label
    keys = sorted(buckets)
    means = [sum(buckets[k]) / len(buckets[k]) for k in keys]
    best = None
    sign = 1 if goal == 'gain' else -1
    for i in range(1, len(keys)):
        change = means[i] - means[i - 1]
        if change * sign > 0 and (best is None
                                  or change * sign > best['change'] * sign):
            best = {'label': labels[keys[i]], 'change': round(change, 1)}
    return {
        'start': round(first, 1),
        'end': round(last, 1),
        'change': round(last - first, 1),
        'goal': goal,
        'points': [round(m, 1) for m in means],
        'best': best,
    }


def peers_streaks(kind, start, end):
    """Every client's best streak in the period, cached a while: the
    same for everyone who opens this recap."""

    key = f'recap-peers:{kind}:{start.isoformat()}'
    found = cache.get(key)
    if found is not None:
        return found
    by_user = defaultdict(list)
    for entry in FoodDiary.objects.filter(
            date__gte=start, date__lte=end,
            user__role=User.Roles.USER).order_by('date'):
        if has_food(entry):
            by_user[entry.user_id].append(entry)
    found = [best_streak(entries)[0] for entries in by_user.values()]
    cache.set(key, found, PEERS_CACHE)
    return found


def top_share(mine, peers):
    """«Top N%» by the best streak: the share of clients at least as
    good, rounded up; None with too few clients or no streak."""

    if mine == 0 or len(peers) < MIN_PEERS:
        return None
    better_or_same = sum(1 for p in peers if p >= mine)
    return max(1, ceil(100 * better_or_same / len(peers)))


def workouts_part(user, start, end):
    from programs.models import WorkoutLog

    logs = list(WorkoutLog.objects.filter(
        user=user, done_on__gte=start, done_on__lte=end,
    ).select_related('day__program'))
    if not logs:
        return None
    programs = defaultdict(int)
    for log in logs:
        programs[log.day.program.title] += 1
    favourite = max(programs.items(), key=lambda item: item[1])[0]
    return {'count': len(logs), 'program': favourite}


def recap(user, kind, start, today):
    """The recap's numbers, or None when the period isn't open or has
    too little in the diary."""

    period = period_of(kind, start)
    if period is None:
        return None
    start, end = period
    until = min(end, today)
    entries = logged_days(user, start, until)
    if len(entries) < MIN_LOGGED[kind]:
        return None
    since = entries[0].date
    norm = sum(1 for e in entries if in_norm(e))
    near = sum(1 for e in entries if not in_norm(e) and near_norm(e))
    streak, streak_from, streak_to = best_streak(entries)
    protein_days = [e for e in entries if e.protein_target]
    protein_ok = sum(1 for e in protein_days
                     if e.protein_actual >= e.protein_target)
    goal = goal_of(user)
    return {
        'kind': kind,
        'title': title(kind, start),
        'start': start.isoformat(),
        'end': end.isoformat(),
        'since': since.isoformat(),
        'until': until.isoformat(),
        'name': user.first_name,
        'days': {
            'logged': len(entries),
            'norm': norm,
            'near': near,
            'off': len(entries) - norm - near,
        },
        'weight': weight_part(user, kind, since, until, goal),
        'streak': {
            'best': streak,
            'from': streak_from and streak_from.isoformat(),
            'to': streak_to and streak_to.isoformat(),
            'top': top_share(streak, peers_streaks(kind, start, until)),
        } if streak else None,
        'protein': {
            'kg': round(sum(e.protein_actual or 0 for e in entries) / 1000,
                        1),
            'days_ok': (round(100 * protein_ok / len(protein_days))
                        if protein_days else None),
        },
        'workouts': workouts_part(user, start, until),
    }


def ready(user, today):
    """The recaps ready to watch: the newest month, quarter, half-year
    and year with enough in the diary, shortest first —
    [{'kind', 'start', 'title'}]."""

    from recap.periods import latest

    found = []
    for kind, start in latest(today):
        _, end = period_of(kind, start)
        if len(logged_days(user, start, min(end, today))) >= MIN_LOGGED[kind]:
            found.append({'kind': kind, 'start': start.isoformat(),
                          'title': title(kind, start)})
    return found
