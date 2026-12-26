"""Numbers for the «Поделиться» pictures (share/template/share.html →
window.renderShare). The variants in groups:

    1–3, 11–12   a day of food      (date)
    4–5, 13–15   a week of food     (monday)
    6–7          weight over weeks  (weeks: 3, 6, 12 or 26)
    8–10, 16–18  a training program (program slug; 8, 9, 16, 17 and 18
                 also a day of it — by default the latest one done; 16
                 and 18 also a day not done yet)
    19–20        the streak of days in the norm (date: its last day)
    21–22        «До и после» (two months of progress photos)
    23–24        a recap, «Итоги» (kind, start: its period)
    25           a medal of the achievements (medal: its id, date: earned)

    26–29        selected workouts, effort, volume, best weight

The program pictures leave out calories burned: they are about the
training, not the energy.

Each builder returns the dict the template draws, or None when the person
has nothing to show for it. The numbers follow the bot's reports
(tgbot/digest.py, tgbot/cards.py), so the picture, the report and the app
agree.
"""

import re
from datetime import date, timedelta

from django.db.models import Max

from share import wearable, weekly
from activity.cycles import burned as energy_by_date
from programs.access import current_day, day_date, day_number, origin
from programs.models import (
    ProgramDay, ProgramEnrollment, WorkoutLog,
)
from tgbot.cards import energy_of
from tgbot.digest import (
    MONTHS, burned_on, day_month, days_word, diary_by_date, has_food, in_norm,
    norm_streak, weights_by_date,
)
from training.models import BodyStatsDiary

GROUPS = {1: 'day', 2: 'day', 3: 'day', 11: 'day', 12: 'day',
          4: 'week', 5: 'week', 13: 'week', 14: 'week', 15: 'week',
          6: 'weight', 7: 'weight',
          8: 'program', 9: 'program', 10: 'program', 16: 'program',
          17: 'program', 18: 'program', 19: 'streak', 20: 'streak',
          21: 'photos', 22: 'photos', 23: 'recap', 24: 'recap',
          25: 'medal', 26: 'training', 27: 'training',
          28: 'training', 29: 'training', 30: 'program', 31: 'program',
          **dict.fromkeys(wearable.FIELDS, 'wearable'),
          44: 'day', 45: 'day', 46: 'week', 47: 'week',
          48: 'weight', 49: 'streak', 50: 'program'}
# The app's medals (src/features/stats/medals/art.ts); the app counts what
# is earned, the picture only draws the medal it is asked for.
MEDAL_ID = re.compile(
    r'(?:(?:kg|up)-[13]|pct-(?:5|10)|half|goal|streak-(?:7|14|30|100)'
    r'|log-(?:30|100)|wo-(?:1|10|25|50|100)|wk-(?:4|8|12)|h-(?:10|50)'
    r'|pr-(?:7|30)|bj-(?:1|7|30)|sp-(?:run|strength|functional|crossfit'
    r'|hyrox|cardio|bike|swim|yoga|game)-(?:5|25|50|100))')
# A streak this long gets the bot's congratulations and the app's invite.
MILESTONES = (7, 14, 30)
# Need the workout done (a result to show).
NEEDS_LOG = (8, 9, 17, 30, 31, 50)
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
    total = sum(energy_by_date(user, date__range=(since, until)).values())
    return total or None


# ----- 1–3, 11–12: a day of food ---------------------------------------------

def day_data(user, day, variant):
    entry = diary_by_date(user, day, day).get(day)
    if not has_food(entry):
        return None
    streak = norm_streak(user, day)
    data = {
        'date': day_month(day),
        'calories': round(entry.calories_actual),
        'target': round(entry.calories_target or 0),
        'protein': round(entry.protein_actual or 0),
        'fat': round(entry.fat_actual or 0),
        'carbs': round(entry.carbohydrate_actual or 0),
        'targets': {
            'protein': round(entry.protein_target or 0),
            'fat': round(entry.fat_target or 0),
            'carbs': round(entry.carbohydrate_target or 0),
        },
        'streak': streak,
        'streakWord': days_word(streak),
    }
    if variant in (2, 45):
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


# ----- 4–5, 13–15: a week of food --------------------------------------------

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

    def day(i):
        entry = diary.get(monday + timedelta(days=i))
        logged = has_food(entry)
        return {'wd': WEEKDAYS[i],
                'calories': round(entry.calories_actual) if logged else 0,
                'target': round(entry.calories_target or 0) if logged else 0,
                'norm': in_norm(entry) if logged else None}

    def mean(field):
        # A day typed in by hand may carry calories alone: fat and carbs
        # stay empty, and those days don't count toward their mean.
        values = [getattr(e, field) for e in logged
                  if getattr(e, field) is not None]
        return round(average(values)) if values else 0

    def mean_target(field):
        values = [getattr(e, field) for e in logged if getattr(e, field)]
        return round(average(values)) if values else 0

    return {
        'range': week_range(monday),
        'days': [day(i) for i in range(7)],
        'target': round(average(targets)) if targets else 0,
        'inNorm': sum(1 for e in logged if in_norm(e)),
        'logged': len(logged),
        'calories': round(average(e.calories_actual for e in logged)),
        'protein': mean('protein_actual'),
        'fat': mean('fat_actual'),
        'carbs': mean('carbohydrate_actual'),
        'targets': {'protein': mean_target('protein_target'),
                    'fat': mean_target('fat_target'),
                    'carbs': mean_target('carbohydrate_target')},
        'balance': energy['balance'] if energy else None,
        'burned': burned_between(user, monday, sunday),
        'weightChange': change,
    }


# ----- 6–7: weight over a period ---------------------------------------------

def weight_data(user, weeks, today):
    """Weekly averages over the period (as in the app, not single
    weigh-ins): the first against the last."""

    since = today - timedelta(days=weeks * 7 - 1)
    weights = weights_by_date(user, since, today)
    points, weeks_of = [], []
    for week in range(weeks):
        start = since + timedelta(days=7 * week)
        value = average(w for d, w in weights.items()
                        if start <= d < start + timedelta(days=7))
        if value is not None:
            points.append(round(value, 1))
            weeks_of.append(week)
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
        # Kilograms a week on average: the period's pace.
        'perWeek': round(change / (weeks_of[-1] - weeks_of[0]), 1),
        'waist': (round(waists[-1] - waists[0])
                  if len(waists) > 1 and waists[-1] != waists[0] else None),
    }


# ----- 8–10, 16–17: a training program ---------------------------------------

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
        'date': day_month(log.done_on),
        'feel': f'{log.feel}/5' if log.feel else None,
    }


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
    }


def program_week_data(user, program_day):
    """The program's week around a day: each training day of it, what it
    was and whether it's done (with the result)."""

    program = program_day.program
    week = (program_day.day - 1) // 7
    days = ProgramDay.objects.filter(
        program=program, day__gt=week * 7, day__lte=week * 7 + 7,
    ).order_by('day')
    logs = {lg.day_id: lg for lg in WorkoutLog.objects.filter(
        user=user, day__in=days)}
    total = total_days(program)
    rows = []
    for day in days:
        done = logs.get(day.pk)
        result = (done.result.strip() if done else '')
        rows.append({
            'day': day.day,
            'title': day.title,
            'done': done is not None,
            'result': result if len(result) <= 12 else '',
            'current': day.pk == program_day.pk,
        })
    return {
        'program': program.title,
        'week': week + 1,
        'weeks': (total + 6) // 7,
        'rows': rows,
        'done': sum(1 for r in rows if r['done']),
    }


# A round's header: «3 сета:», «А. 2:30х5 сетов:», «18 сетов: 0:45/0:30»
# (the words after the colon kept).
ROUND = re.compile(r'^(.{0,40}?\b(?:сет|раунд|блок|круг)\w*)\s*:\s*(.*)$',
                   re.I)
# A station of an interval: «А: максимум кал на гребле».
STATION = re.compile(r'^[А-ЯA-Z]\s*[:.)]\s+\S')
SKIPPED = re.compile(r'^[-–—=]{3,}$|^\+$|^https?://')


def classify(line):
    """(what, text) of a line of a workout: 'section', 'blank', 'note',
    'opens' (a note opening a block: «*упрощённая версия:»), 'optional',
    'item', 'head' or None (left out)."""

    if line.startswith('#'):
        return 'section', line.lstrip('#').strip()
    if not line:
        return 'blank', ''
    if SKIPPED.match(line):
        return None, ''
    if line.startswith('*'):
        return ('opens' if line.endswith(':') else 'note'), ''
    if re.match(r'^опционал', line, re.I):
        return 'optional', ''
    if re.match(r'^[•\-–]\s*', line):
        return 'item', re.sub(r'^[•\-–]\s*', '', line).rstrip('*').strip()
    head = ROUND.match(line)
    if head and head.group(2):
        return 'head', f'{head.group(1)} · {head.group(2).rstrip("*").strip()}'
    if head or line.endswith(':'):
        return 'head', line.rstrip(':').rstrip('*').strip()
    if STATION.match(line):
        return 'item', line.rstrip('*').strip()
    return None, ''


def workout_sections(text):
    """The workout text (programs' «## раздел», «3 раунда:», «- пункт») as
    sections of round headers and exercises. Left out: links, the
    coach's notes («*…») with what a note opens («*упрощённая версия:»
    up to the next empty line) and the optional part of a section."""

    sections = []
    skip = None  # 'block' up to an empty line, 'section' up to the next
    for raw in text.replace('\r\n', '\n').split('\n'):
        what, value = classify(' '.join(raw.split()))
        if what == 'section':
            sections.append({'title': value, 'lines': []})
            skip = None
        elif what == 'blank':
            skip = None if skip == 'block' else skip
        elif skip is None and what in ('opens', 'optional'):
            skip = 'block' if what == 'opens' else 'section'
        elif skip is None and what in ('item', 'head'):
            if not sections:
                sections.append({'title': '', 'lines': []})
            sections[-1]['lines'].append([what, value])
    return [s for s in sections if any(k == 'item' for k, _ in s['lines'])]


SIDE = re.compile(r'разминк|заминк|растяжк|мобильн', re.I)


def share_room(sections, limit):
    """How many lines of each section fit: each first up to its first
    exercise (round headers with it), then one more each in turn."""

    taken = [next((i + 1 for i, (kind, _) in enumerate(s['lines'])
                   if kind == 'item'), 1) for s in sections]
    left = limit - sum(bool(s['title']) for s in sections) - sum(taken)
    while left > 0:
        growing = [i for i, s in enumerate(sections)
                   if taken[i] < len(s['lines'])]
        if not growing:
            break
        for i in growing[:left]:
            taken[i] += 1
        left -= len(growing[:left])
    return taken


def summary_lines(text, limit=18):
    """The workout cut to what fits a picture: every part shown, each cut
    to its share of the room, line by line in turn — a long first part
    doesn't push the metcon out. Warm-up and cool-down go when it's
    long; a part cut short ends in «…»."""

    sections = workout_sections(text)

    def size(parts):
        return sum(len(s['lines']) + bool(s['title']) for s in parts)

    if size(sections) > limit:
        main = [s for s in sections if not SIDE.search(s['title'])]
        sections = main or sections
    # Room for at least a title and two lines each.
    sections = sections[:max(1, limit // 3)]
    taken = share_room(sections, limit)
    shown = []
    for section, count in zip(sections, taken):
        lines = [list(line) for line in section['lines'][:count]]
        while lines and lines[-1][0] == 'head':
            lines.pop()
        if not lines:
            continue
        if count < len(section['lines']):
            lines[-1][1] += ' …'
        shown.append({'title': section['title'], 'lines': lines})
    return shown


def content_data(user, program_day, log, when):
    """What the workout of a day was: its title and a short list of what's
    in it, at the level done (else the base one), with the result."""

    level = log.level if log else 'base'
    text = getattr(program_day, level, '') or program_day.base
    result = log.result.strip() if log else ''
    return {
        'program': program_day.program.title,
        'day': program_day.day,
        'total': total_days(program_day.program),
        'title': program_day.title,
        'date': day_month(when) if when else '',
        'level': (dict(WorkoutLog.Level.choices).get(level)
                  if log and level != 'base' else None),
        'sections': summary_lines(text),
        'done': log is not None,
        'result': result if len(result) <= 12 else '',
    }


def progress_data(log, today):
    """How far into the program, with the workout of that day."""

    program = log.day.program
    planned = ProgramDay.objects.filter(program=program).count()
    done = WorkoutLog.objects.filter(user=log.user,
                                     day__program=program).count()
    workout = workout_data(log)
    return {
        'program': program.title,
        'day': log.day.day,
        'total': workout['total'],
        'done': done,
        'planned': planned,
        'percent': min(100, round(done / planned * 100)) if planned else 0,
        'doneWord': plural(done, 'тренировка', 'тренировки', 'тренировок'),
        'title': workout['title'],
        'date': workout['date'],
        'result': workout['hero'] if workout['hero'] != '✓' else '',
    }


# ----- choosing --------------------------------------------------------------

def parse_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def find_log(user, params):
    """The person's own log: by id, by program and day, else the latest
    (in the program, if one is given)."""

    logs = WorkoutLog.objects.select_related(
        'day', 'day__program', 'user').filter(user=user)
    if str(params.get('log') or '').isdigit():
        return logs.filter(pk=params['log']).first()
    if params.get('program'):
        logs = logs.filter(day__program__slug=params['program'])
        if str(params.get('day')).isdigit():
            return logs.filter(day__day=params['day']).first()
    return logs.order_by('-done_on', '-pk').first()


# Reserved selector outside the slug alphabet. For this collection the
# day key is the owner's workout id, never a date or a program log id.
OWN = ':own'


def own_options(user, today):
    from programs.models import DeviceSession

    sensors = {}
    for row in DeviceSession.objects.filter(
            user=user, reviewed_at__isnull=False, own__done=True,
            own__user=user).only('own_id', 'source').order_by('-started'):
        sensors.setdefault(row.own_id, []).append(
            dict(id=row.pk, name=row.get_source_display()))
    items = user.own_workouts.only(
        'done_on', 'title', 'kind', 'done').order_by('-done_on', '-pk')
    days = [dict(day=w.pk, sensors=sensors.get(w.pk, []),
                 date=w.done_on.isoformat(), done=w.done,
                 label=f'{date_label(w.done_on, today)} · {w.label}')
            for w in items]
    return [dict(program=OWN, label='Свои тренировки',
                 days=days)] if days else []


def own_sections(item):
    lines = []
    for line in item.note.splitlines():
        line = line.strip()
        if classify(line)[0] is None and not SKIPPED.match(line):
            line = '- ' + line
        lines.append(line)
    for row in item.exercises or []:
        if not isinstance(row, dict) or not row.get('name'):
            continue
        sets = []
        for rep in row.get('sets') or []:
            if isinstance(rep, dict) and rep.get('value') is not None:
                part = f"{rep['value']} {row.get('unit', '')}"
                if rep.get('kg') is not None:
                    part += f" × {rep['kg']} кг"
                sets.append(part)
        lines.append('- ' + row['name'] + ' ' + ', '.join(sets))
    return summary_lines('\n'.join(lines) or '- ' + item.label)


def own_build(user, variant, params):
    key = str(params.get('day', ''))
    if not key.isdecimal() or len(key) > 18:
        return None
    item = user.own_workouts.filter(pk=int(key)).first()
    if not item or (not item.done and variant not in (16, 18)):
        return None
    start = item.done_on - timedelta(days=item.done_on.weekday())
    week = list(user.own_workouts.filter(
        done_on__range=(start, start + timedelta(days=6))
    ).order_by('done_on', 'pk'))
    if item not in week:
        return None
    done = sum(w.done for w in week)
    total = len(week)
    result = item.result.strip() if item.done else ''
    data = dict(own=True, program='Своя тренировка', title=item.label,
                date=day_month(item.done_on), day=week.index(item) + 1,
                total=total, percent=round(100 * done / total),
                result=result if len(result) <= 12 else '',
                span=week_range(start))
    if params.get('sensor') and variant in (8, 18):
        from programs.import_whoop import minutes
        from programs.models import DeviceSession

        key = str(params['sensor'])
        if not item.done or not key.isdecimal() or len(key) > 18:
            return None
        row = DeviceSession.objects.filter(
            user=user, own=item, reviewed_at__isnull=False, pk=int(key)
        ).first()
        if not row:
            return None
        keys = ('avg_hr', 'max_hr', 'strain', 'kcal', 'distance_m',
                'z0', 'z1', 'z2', 'z3', 'z4', 'z5')
        data['sensor'] = dict(
            name=row.get_source_display(), minutes=minutes(row),
            **{k: row.metrics[k] for k in keys
               if isinstance(row.metrics.get(k), (int, float))})
    if variant in (10, 16, 17):
        return own_week(data, item, week, done, variant)
    if variant == 18:
        data.update(done=item.done, sections=own_sections(item))
        return data
    short = result and len(result) <= 10 and not re.search(r'[;\n]', result)
    hero = result if short else (
        f'{item.minutes} мин' if item.minutes else '✓')
    data.update(hero=hero, heroLabel='результат' if short else (
        'длительность' if item.minutes else 'тренировка сделана'),
        rows=[] if short else result_rows(result),
        feel=f'{item.feel}/5' if item.feel else None)
    return data


def own_week(data, item, week, done, variant):
    word = plural(done, 'тренировка', 'тренировки', 'тренировок')
    data.update(program='Моя неделя', planned=len(week),
                done=done, doneWord=word)
    if variant == 10:
        data.update(title='Итог недели', workouts=done, workoutsWord=word)
    if variant == 16:
        data.update(week=item.done_on.isocalendar()[1], rows=[
            dict(day=w.done_on.strftime('%d.%m'), title=w.label,
                 done=w.done, current=w == item, result='') for w in week])
    return data


def program_build(user, variant, params, today):
    if params.get('program') == OWN:
        return own_build(user, variant, params)
    enrollments = ProgramEnrollment.objects.select_related(
        'program', 'user').filter(user=user)
    enrollment = (enrollments.filter(program__slug=params['program'])
                  .first() if params.get('program')
                  else enrollments.order_by('-started_on').first())
    if variant == 10:
        return program_data(enrollment, today) if enrollment else None
    log = find_log(user, params)
    if log is None and variant in NEEDS_LOG:
        return None
    if variant in (8, 9, 30, 31, 50):
        return workout_data(log)
    if variant == 17:
        return progress_data(log, today)
    # 16 and 18 also for a day not done yet — of the person's own program.
    program_day = log.day if log else None
    if (program_day is None and enrollment is not None
            and str(params.get('day')).isdigit()):
        program_day = ProgramDay.objects.select_related('program').filter(
            program=enrollment.program, day=params['day']).first()
    if program_day is None:
        return None
    if variant == 16:
        return program_week_data(user, program_day)
    when = log.done_on if log else (
        day_date(enrollment, program_day.day) if enrollment else None)
    return content_data(user, program_day, log, when)


def period_of(params):
    try:
        weeks = int(params.get('weeks') or 6)
    except ValueError:
        raise ValueError('weeks')
    if weeks not in PERIODS:
        raise ValueError('weeks')
    return weeks


def weekly_picture(user, params, today, group, variant):
    day = parse_date(params.get('date')) or today
    monday = day - timedelta(days=day.weekday())
    if group == 'training':
        return weekly.summary(user, monday, today, params, variant, week_range)
    return week_data(user, monday)


def build(user, variant, params, today):
    """The template's data for this person, or None (nothing to show).
    Raises ValueError for parameters that make no sense."""

    # Both series use the same permission checks and field selection.
    if 51 <= variant <= 100:
        data = build(user, variant - 50, params, today)
        return dict(data, variant=variant) if data else None
    group = GROUPS.get(variant)
    if group is None:
        raise ValueError('variant')
    if group == 'wearable':
        return wearable_card(user, variant, params, today)
    return standard_card(user, variant, params, today, group)


def wearable_card(user, variant, params, today):
    day = parse_date(params.get('date')) or today
    data = wearable.readings(user, today, day).get(day, {}).get(variant)
    if data:
        data.update(date=day_month(day), variant=variant)
    return data


def standard_card(user, variant, params, today, group):
    if group == 'day':
        day = parse_date(params.get('date')) or today
        data = day_data(user, day, variant)
    elif group in ('week', 'training'):
        data = weekly_picture(user, params, today, group, variant)
    elif group == 'weight':
        data = weight_data(user, period_of(params), today)
    elif group == 'streak':
        data = streak_data(user, parse_date(params.get('date')), today)
    elif group == 'photos':
        data = photos_data(user, params)
    elif group == 'recap':
        data = recap_data(user, *recap_period(user, params, today), today)
    elif group == 'medal':
        data = medal_data(params)
    else:
        data = program_build(user, variant, params, today)
    if data is not None:
        data['variant'] = variant
    return data


def medal_data(params):
    """A medal and the day it was earned, if the app says which."""

    if not MEDAL_ID.fullmatch(params.get('medal') or ''):
        raise ValueError('medal')
    earned = parse_date(params.get('date'))
    return {'medal': params['medal'],
            'date': f'{day_month(earned)} {earned.year}' if earned else ''}


def photo_src(photo):
    """The photo inside the picture's data (the template opens no
    files): a JPEG data URI."""

    import base64

    with photo.image.open('rb') as file:
        return 'data:image/jpeg;base64,' + base64.b64encode(
            file.read()).decode()


def months_between(first, last):
    return (last.year - first.year) * 12 + last.month - first.month


def photos_data(user, params):
    """«До и после»: the pose's photos of two months and what changed
    between them (only a drop — a gain isn't something to post). None if
    either photo is missing. `before`/`after` — the months, `pose`."""

    from checkins.models import ProgressPhoto
    from checkins.photos import MONTHS as NAMES, SHORT, month_numbers

    pose = params.get('pose') or 'front'
    if pose not in ProgressPhoto.Pose.values:
        raise ValueError('pose')
    first = parse_date(params.get('before'))
    last = parse_date(params.get('after'))
    if first is None or last is None:
        raise ValueError('months')
    first, last = sorted((first.replace(day=1), last.replace(day=1)))
    if first == last:
        raise ValueError('months')
    photos = {p.month: p for p in ProgressPhoto.objects.filter(
        user=user, pose=pose, month__in=(first, last))}
    if len(photos) < 2:
        return None
    a, b = month_numbers(user, first), month_numbers(user, last)
    data = {'pose': pose, 'weight': None, 'waist': None,
            'weightFrom': None, 'weightTo': None,
            'waistFrom': None, 'waistTo': None}
    if a['weight'] and b['weight'] and b['weight'] < a['weight']:
        data.update(weight=round(b['weight'] - a['weight'], 1),
                    weightFrom=a['weight'], weightTo=b['weight'])
    if a['waist'] and b['waist'] and b['waist'] < a['waist']:
        data.update(waist=round(b['waist'] - a['waist'], 1),
                    waistFrom=a['waist'], waistTo=b['waist'])
    n = months_between(first, last)
    data['period'] = f'{n} {plural(n, "месяц", "месяца", "месяцев")}'
    for key, month in (('before', first), ('after', last)):
        data[key] = {'month': NAMES[month.month - 1],
                     'short': SHORT[month.month - 1],
                     'src': photo_src(photos[month])}
    return data


def photo_options(user):
    """The months with photos, newest first, and the poses of each — or
    None under two months."""

    from checkins.models import ProgressPhoto
    from checkins.photos import MONTHS as NAMES

    months = {}
    for month, pose in (ProgressPhoto.objects.filter(user=user)
                        .values_list('month', 'pose')):
        months.setdefault(month, set()).add(pose)
    if len(months) < 2:
        return None
    return [{'month': m.isoformat(),
             'label': f'{NAMES[m.month - 1]} {m.year}',
             'poses': [p for p in ProgressPhoto.Pose.values
                       if p in months[m]]}
            for m in sorted(months, reverse=True)]


def current_streak(user, today):
    # As on the home screen, today's diary is still provisional.
    last = today - timedelta(days=1)
    return completed_streak(user, last), last


def completed_streak(user, last):
    from training.models import FoodDiary

    rows = FoodDiary.objects.filter(user=user, date__lte=last)
    count = 0
    for entry in rows.order_by('-date').iterator():
        if (entry.date != last - timedelta(days=count)
                or not (entry.calories_target or entry.protein_target)
                or not has_food(entry) or not in_norm(entry)):
            break
        count += 1
    return count


def streak_range(first, last):
    if first.month == last.month:
        return f'{first.day}–{last.day} {MONTHS[last.month - 1]}'
    return f'{day_month(first)} – {day_month(last)}'


def streak_data(user, day, today):
    # The evening bot links to an explicit date including today.
    # The ordinary share picker still defaults to completed days only.
    last = day if day and day <= today else today - timedelta(days=1)
    streak = completed_streak(user, last)
    if streak < 2:
        return None
    first = last - timedelta(days=streak - 1)
    return {'streak': streak, 'streakWord': days_word(streak),
            'range': streak_range(first, last), 'date': last.isoformat()}


def date_label(day, today):
    """«Сегодня», «Вчера», else «вт, 1 декабря»."""

    if day == today:
        return 'Сегодня'
    if day == today - timedelta(days=1):
        return 'Вчера'
    return f'{WEEKDAYS[day.weekday()].lower()}, {day_month(day)}'


def program_option(enrollment, today, logs):
    """A program with its training days of the last two weeks, newest
    first, done or not: a picture can be of any of them (the ones with a
    result only when done)."""

    program = enrollment.program
    numbers = set(ProgramDay.objects.filter(program=program)
                  .values_list('day', flat=True))
    done = {log.day.day for log in logs
            if log.day.program_id == program.pk}
    days = []
    for back in range(14):
        when = today - timedelta(days=back)
        if when < enrollment.started_on:
            break
        number = day_number(enrollment, when)
        if number in numbers:
            days.append({'day': number, 'date': when.isoformat(),
                         'label': date_label(when, today),
                         'done': number in done})
    return {'program': program.slug, 'label': program.title, 'days': days}


def options(user, today):
    """What the person can make a picture of, newest first — the choices
    on the app's share screen."""

    diary = diary_by_date(user, today - timedelta(days=27), today)
    food_days = sorted((d for d, e in diary.items() if has_food(e)),
                       reverse=True)
    burned = energy_by_date(user, date__in=food_days[:10])
    days = [{'date': d.isoformat(), 'label': date_label(d, today),
             'energy': d in burned}
            for d in food_days[:10]]
    mondays = sorted({d - timedelta(days=d.weekday()) for d in food_days},
                     reverse=True)
    weeks = [{'date': m.isoformat(),
              'label': 'Эта неделя' if m <= today <= m + timedelta(days=6)
              else week_range(m)}
             for m in mondays[:4]]
    weight = [{'weeks': n, 'label': label} for n, label in PERIODS.items()
              if weight_data(user, n, today)]
    logs = list(WorkoutLog.objects.select_related('day', 'day__program')
                .filter(user=user).order_by('-done_on', '-pk')[:60])
    programs = [program_option(e, today, logs)
                for e in (ProgramEnrollment.objects.select_related('program')
                          .filter(user=user).order_by('-started_on'))
                if current_day(e, today) >= 1]
    streak, last = current_streak(user, today)
    device = [{'date': d.isoformat(), 'label': date_label(d, today),
               'variants': list(cards)}
              for d, cards in wearable.readings(user, today).items()]
    return {'days': days, 'weeks': weeks, 'weight': weight,
            'wearable': device,
            'programs': programs + own_options(user, today),
            'training': weekly.choices(user, today, week_range),
            'streak': ({'days': streak, 'date': last.isoformat(),
                        'label': f'{streak} {days_word(streak)}'}
                       if streak >= 2 else None),
            'photos': photo_options(user),
            'recaps': recap_ready(user, today),
            'reason': reason(user, today, logs, programs)}


def reason(user, today, logs, programs):
    """The best occasion to invite sharing right now — the app's
    «покажите это» block — or None. `key` changes with the occasion, so a
    block closed once comes back for the next one."""

    yesterday = (today - timedelta(days=1)).isoformat()
    streak, last = current_streak(user, today)
    # A milestone comes first: it happens once.
    if streak in MILESTONES:
        return streak_reason(streak, last)
    fresh = fresh_recap(user, today)
    if fresh:
        return fresh
    for item in programs:
        enrollment = ProgramEnrollment.objects.select_related(
            'program', 'user').get(user=user, program__slug=item['program'])
        data = program_data(enrollment, today)
        if data and data['finished'] and data['workouts']:
            return {'key': f'program-{item["program"]}',
                    'title': 'Программа пройдена — покажите это 🏆',
                    'variant': 10, 'params': {'program': item['program']}}
    if logs and logs[0].done_on.isoformat() >= yesterday:
        log = logs[0]
        return {'key': f'workout-{log.pk}',
                'title': 'Тренировка сделана — покажите её 💪',
                'variant': 9, 'params': {'program': log.day.program.slug,
                                         'day': log.day.day}}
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
    if streak >= 3:
        return streak_reason(streak, last)
    return None


def streak_reason(streak, last):
    return {'key': f'streak-{last.isoformat()}',
            'title': f'🔥 {streak} {days_word(streak)} подряд в норме',
            'variant': 19, 'params': {'date': last.isoformat()}}


# ----- 23–24: a recap («Итоги») ----------------------------------------------

RECAP_HEADS = {'month': 'Итоги месяца', 'quarter': 'Итоги квартала',
               'half': 'Итоги полугодия', 'year': 'Итоги года'}
# A recap is the occasion to share for a week after it opens.
RECAP_FRESH_DAYS = 7


def recap_period(user, params, today):
    """(kind, start) asked for, else the newest ready one. ValueError
    for a period that isn't one or isn't open yet."""

    from recap.periods import is_open, period_of

    kind = params.get('kind')
    start = parse_date(params.get('start'))
    if not kind and not start:
        found = recap_ready(user, today)
        if not found:
            return 'month', None
        kind, start = found[0]['kind'], date.fromisoformat(found[0]['start'])
    if (start is None or period_of(kind, start) is None
            or not is_open(kind, start, today)):
        raise ValueError('start')
    return kind, start


def recap_ready(user, today):
    from recap.stats import ready

    return ready(user, today)


def recap_data(user, kind, start, today):
    """The recap's picture: the weight change, the best streak and the
    share of days in the norm. None if there's no recap."""

    from recap.stats import recap

    if start is None:
        return None
    found = recap(user, kind, start, today)
    if found is None:
        return None
    days = found['days']
    weight = found['weight']
    streak = found['streak']['best'] if found['streak'] else 0
    return {
        'kind': kind,
        'start': start.isoformat(),
        'head': RECAP_HEADS[kind],
        'title': found['title'],
        'weight': weight['change'] if weight else None,
        'weightFrom': weight['start'] if weight else None,
        'weightTo': weight['end'] if weight else None,
        'normPct': round(100 * days['norm'] / days['logged']),
        'logged': days['logged'],
        'loggedWord': days_word(days['logged']),
        'streak': streak,
        'streakWord': days_word(streak),
    }


def fresh_recap(user, today):
    """The «покажите это» block for a recap opened in the last week."""

    from recap.periods import opened_on, phrase

    for item in reversed(recap_ready(user, today)):
        start = date.fromisoformat(item['start'])
        age = (today - opened_on(item['kind'], start)).days
        if 0 <= age < RECAP_FRESH_DAYS:
            return {'key': f'recap-{item["kind"]}-{item["start"]}',
                    'title': f'Итоги за {phrase(item["kind"], start)} готовы '
                             '— покажите их 🏁',
                    'variant': 23,
                    'params': {'kind': item['kind'],
                               'start': item['start']}}
    return None
