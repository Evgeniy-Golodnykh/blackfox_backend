"""Numbers for the «Поделиться» pictures (share/template/share.html →
window.renderShare). Ten variants in five groups:

    1–3  a day of food      (date)
    4–5  a week of food     (monday)
    6–7  weight over weeks  (weeks: 3, 6, 12 or 26)
    8–9  a logged workout   (log id, or program slug + day)
    10   a training program (program slug)

Each builder returns the dict the template draws, or None when the person
has nothing to show for it. The numbers follow the bot's reports
(tgbot/digest.py, tgbot/cards.py), so the picture, the report and the app
agree.
"""

import re
from datetime import date, timedelta

from django.db.models import Max, Sum

from activity.models import ActivityDay
from programs.access import current_day, origin
from programs.models import ProgramDay, ProgramEnrollment, WorkoutLog
from tgbot.cards import energy_of
from tgbot.digest import (
    MONTHS, burned_on, day_month, days_word, diary_by_date, has_food, in_norm,
    norm_streak, weights_by_date,
)
from training.models import BodyStatsDiary

GROUPS = {1: 'day', 2: 'day', 3: 'day', 4: 'week', 5: 'week',
          6: 'weight', 7: 'weight', 8: 'workout', 9: 'workout',
          10: 'program'}
PERIODS = {3: '3 недели', 6: '6 недель', 12: '3 месяца', 26: 'полгода'}
WEEKDAYS = ('Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс')


def plural(n, one, few, many):
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def average(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def week_range(monday):
    """«24–30 ноября», or «28 ноября – 4 декабря» across months."""

    sunday = monday + timedelta(days=6)
    if monday.month == sunday.month:
        return f'{monday.day}–{sunday.day} {MONTHS[sunday.month - 1]}'
    return f'{day_month(monday)} – {day_month(sunday)}'


def burned_between(user, since, until):
    total = ActivityDay.objects.filter(
        user=user, date__gte=since, date__lte=until,
    ).aggregate(total=Sum('calories_burned'))['total']
    return total or None


# ----- 1–3: a day of food ---------------------------------------------------

def day_data(user, day, variant):
    entry = diary_by_date(user, day, day).get(day)
    if not has_food(entry):
        return None
    streak = norm_streak(user, day)
    data = {
        'date': day_month(day),
        'calories': round(entry.calories_actual),
        'target': round(entry.calories_target or 0),
        'protein': round(entry.protein_actual),
        'fat': round(entry.fat_actual),
        'carbs': round(entry.carbohydrate_actual),
        'targets': {
            'protein': round(entry.protein_target or 0),
            'fat': round(entry.fat_target or 0),
            'carbs': round(entry.carbohydrate_target or 0),
        },
        'streak': streak,
        'streakWord': days_word(streak),
    }
    if variant == 2:
        burned = burned_on(user, day)
        if not burned:
            return None  # «Энергия» needs the calories burned
        data.update({
            'eaten': data['calories'],
            'burned': burned,
            'balance': data['calories'] - burned,
            'proteinTarget': data['targets']['protein'],
        })
    return data


# ----- 4–5: a week of food --------------------------------------------------

def week_data(user, monday):
    sunday = monday + timedelta(days=6)
    diary = diary_by_date(user, monday, sunday)
    logged = [e for e in diary.values() if has_food(e)]
    if not logged:
        return None
    targets = [e.calories_target for e in logged if e.calories_target]
    energy = energy_of(user, logged)
    this_week = average(w for _, w in weights_by_date(
        user, monday, sunday).items())
    week_before = average(w for _, w in weights_by_date(
        user, monday - timedelta(days=7), monday - timedelta(days=1)).items())
    change = (round(this_week - week_before, 1)
              if this_week is not None and week_before is not None else None)
    return {
        'range': week_range(monday),
        'days': [
            {'wd': WEEKDAYS[i],
             'calories': round(getattr(diary.get(monday + timedelta(days=i)),
                                       'calories_actual', 0))}
            for i in range(7)
        ],
        'target': round(average(targets)) if targets else 0,
        'inNorm': sum(1 for e in logged if in_norm(e)),
        'logged': len(logged),
        'calories': round(average(e.calories_actual for e in logged)),
        'protein': round(average(e.protein_actual for e in logged)),
        'balance': energy['balance'] if energy else None,
        'burned': burned_between(user, monday, sunday),
        'weightChange': change,
    }


# ----- 6–7: weight over a period --------------------------------------------

def weight_data(user, weeks, today):
    """Weekly averages over the period (as in the app, not single
    weigh-ins): the first against the last."""

    since = today - timedelta(days=weeks * 7 - 1)
    weights = weights_by_date(user, since, today)
    points = []
    for week in range(weeks):
        start = since + timedelta(days=7 * week)
        value = average(w for d, w in weights.items()
                        if start <= d < start + timedelta(days=7))
        if value is not None:
            points.append(round(value, 1))
    if len(points) < 2:
        return None
    start, end = points[0], points[-1]
    change = round(end - start, 1)
    diary = [e for e in diary_by_date(user, since, today).values()
             if has_food(e)]
    energy = energy_of(user, diary)
    waists = list(BodyStatsDiary.objects.filter(
        user=user, date__gte=since, date__lte=today, waist__gt=0,
    ).order_by('date').values_list('waist', flat=True))
    return {
        'period': PERIODS[weeks],
        'start': start,
        'end': end,
        'change': change,
        'changePct': round(change / start * 100) if start else 0,
        'points': points,
        'burned': burned_between(user, since, today),
        'deficit': (round(energy['balance'] / energy['days'])
                    if energy else None),
        'workouts': WorkoutLog.objects.filter(
            user=user, done_on__gte=since, done_on__lte=today).count()
        or None,
        'waist': (round(waists[-1] - waists[0])
                  if len(waists) > 1 and waists[-1] != waists[0] else None),
    }


# ----- 8–9: a logged workout ------------------------------------------------

def total_days(program):
    return ProgramDay.objects.filter(program=program).aggregate(
        last=Max('day'))['last'] or 0


def result_rows(result):
    """«Back squat: 100 кг; Row 2000 м: 7:41» → [label, value] rows."""

    rows = []
    for part in re.split(r'[;\n]+', result):
        part = part.strip()
        if not part:
            continue
        # «Гребля 2000 м: 7:41» — the label ends at the first «: ».
        label, _, value = part.partition(': ')
        rows.append([label.strip(), value.strip()] if value else [part, ''])
    return rows[:4]


def workout_data(log):
    result = log.result.strip()
    short = result and len(result) <= 10 and not re.search(r'[;\n]', result)
    return {
        'program': log.day.program.title,
        'day': log.day.day,
        'total': total_days(log.day.program),
        'title': log.day.title,
        'hero': result if short else '✓',
        'heroLabel': 'результат' if short else 'тренировка сделана',
        'rows': [] if short else result_rows(result),
        'burned': burned_on(log.user, log.done_on),
        'feel': f'{log.feel}/5' if log.feel else None,
    }


# ----- 10: a training program -----------------------------------------------

def program_data(enrollment, today):
    program = enrollment.program
    total = total_days(program)
    if not total:
        return None
    day = current_day(enrollment, today)
    if day < 1:
        return None
    finished = day > total
    reached = min(day, total)
    due = ProgramDay.objects.filter(program=program, day__lte=reached).count()
    done = WorkoutLog.objects.filter(user=enrollment.user,
                                     day__program=program).count()
    first = origin(enrollment)
    last = min(today, first + timedelta(days=total - 1))
    weights = weights_by_date(enrollment.user, first, last)
    at_start = average(w for d, w in weights.items()
                       if d < first + timedelta(days=7))
    at_end = average(w for d, w in weights.items()
                     if d > last - timedelta(days=7))
    return {
        'title': program.title,
        'finished': finished,
        'day': reached,
        'total': total,
        'totalWord': plural(total, 'день', 'дня', 'дней'),
        'workouts': done,
        'workoutsWord': plural(done, 'тренировка', 'тренировки',
                               'тренировок'),
        'percent': min(100, round(done / due * 100)) if due else None,
        'weightChange': (round(at_end - at_start, 1)
                         if at_start is not None and at_end is not None
                         and last - first >= timedelta(days=7) else None),
        'burned': burned_between(enrollment.user, first, last),
    }


# ----- choosing ------------------------------------------------------------

def parse_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def find_log(user, params):
    """The person's own log: by id, by program and day, else the latest."""

    logs = WorkoutLog.objects.select_related(
        'day', 'day__program', 'user').filter(user=user)
    if str(params.get('log') or '').isdigit():
        return logs.filter(pk=params['log']).first()
    if params.get('program') and str(params.get('day')).isdigit():
        return logs.filter(day__program__slug=params['program'],
                           day__day=params['day']).first()
    return logs.order_by('-done_on', '-pk').first()


def build(user, variant, params, today):
    """The template's data for this person, or None (nothing to show).
    Raises ValueError for parameters that make no sense."""

    group = GROUPS.get(variant)
    if group is None:
        raise ValueError('variant')
    if group == 'day':
        day = parse_date(params.get('date')) or today
        data = day_data(user, day, variant)
    elif group == 'week':
        monday = parse_date(params.get('date')) or today
        monday -= timedelta(days=monday.weekday())
        data = week_data(user, monday)
    elif group == 'weight':
        try:
            weeks = int(params.get('weeks') or 6)
        except ValueError:
            raise ValueError('weeks')
        if weeks not in PERIODS:
            raise ValueError('weeks')
        data = weight_data(user, weeks, today)
    elif group == 'workout':
        log = find_log(user, params)
        data = workout_data(log) if log else None
    else:
        enrollments = ProgramEnrollment.objects.select_related(
            'program', 'user').filter(user=user)
        enrollment = (enrollments.filter(program__slug=params['program'])
                      .first() if params.get('program')
                      else enrollments.order_by('-started_on').first())
        data = program_data(enrollment, today) if enrollment else None
    if data is not None:
        data['variant'] = variant
    return data


def options(user, today):
    """What the person can make a picture of, newest first — the choices
    on the app's share screen."""

    diary = diary_by_date(user, today - timedelta(days=27), today)
    food_days = sorted((d for d, e in diary.items() if has_food(e)),
                       reverse=True)
    burned = set(ActivityDay.objects.filter(
        user=user, date__in=food_days[:7], calories_burned__gt=0,
    ).values_list('date', flat=True))
    days = [{'date': d.isoformat(),
             'label': 'Сегодня' if d == today else (
                 'Вчера' if d == today - timedelta(days=1) else day_month(d)),
             'energy': d in burned}
            for d in food_days[:7]]
    mondays = sorted({d - timedelta(days=d.weekday()) for d in food_days},
                     reverse=True)
    weeks = [{'date': m.isoformat(),
              'label': 'Эта неделя' if m <= today <= m + timedelta(days=6)
              else week_range(m)}
             for m in mondays[:4]]
    weight = [{'weeks': n, 'label': label} for n, label in PERIODS.items()
              if weight_data(user, n, today)]
    workouts = [{'log': log.pk,
                 'label': f'{log.day.program.title} · день {log.day.day}',
                 'date': log.done_on.isoformat()}
                for log in WorkoutLog.objects.select_related(
                    'day', 'day__program').filter(user=user)
                .order_by('-done_on', '-pk')[:10]]
    programs = [{'program': e.program.slug, 'label': e.program.title}
                for e in ProgramEnrollment.objects.select_related('program')
                .filter(user=user).order_by('-started_on')
                if current_day(e, today) >= 1]
    return {'days': days, 'weeks': weeks, 'weight': weight,
            'workouts': workouts, 'programs': programs,
            'reason': reason(user, today, workouts, programs)}


def reason(user, today, workouts, programs):
    """The best occasion to invite sharing right now — the app's
    «покажите это» block — or None. `key` changes with the occasion, so a
    block closed once comes back for the next one."""

    yesterday = (today - timedelta(days=1)).isoformat()
    for item in programs:
        enrollment = ProgramEnrollment.objects.select_related(
            'program', 'user').get(user=user, program__slug=item['program'])
        data = program_data(enrollment, today)
        if data and data['finished'] and data['workouts']:
            return {'key': f'program-{item["program"]}',
                    'title': 'Программа пройдена — покажите это 🏆',
                    'variant': 10, 'params': {'program': item['program']}}
    if workouts and workouts[0]['date'] >= yesterday:
        return {'key': f'workout-{workouts[0]["log"]}',
                'title': 'Тренировка сделана — покажите её 💪',
                'variant': 9, 'params': {'log': workouts[0]['log']}}
    monday = today - timedelta(days=today.weekday())
    for start in (monday, monday - timedelta(days=7)):
        week = week_data(user, start)
        if week and week['target'] and week['inNorm'] >= 5:
            return {'key': f'week-{start.isoformat()}',
                    'title': 'Неделя в норме — покажите это 🔥',
                    'variant': 4, 'params': {'date': start.isoformat()}}
    weight = weight_data(user, 6, today)
    if weight and weight['change'] <= -1:
        lost = str(abs(weight['change'])).replace('.', ',')
        return {'key': f'weight-{today.isocalendar()[1]}',
                'title': f'Минус {lost} кг — есть чем гордиться',
                'variant': 6, 'params': {'weeks': 6}}
    streak = norm_streak(user, today) or norm_streak(
        user, today - timedelta(days=1))
    if streak >= 3:
        return {'key': f'streak-{today.isoformat()}',
                'title': f'{streak} {days_word(streak)} подряд в норме 🔥',
                'variant': 1, 'params': {}}
    return None
