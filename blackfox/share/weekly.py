"""Share only the selected sessions and measured results."""
import math
from datetime import timedelta

from programs.models import OwnWorkout, WorkoutLog


def number(x):
    try:
        n = float(x)
    except (ValueError, TypeError, OverflowError):
        return 0
    return n if math.isfinite(n) and 0 < n <= 100000 else 0


def lifts(entry):
    for row in entry.exercises or []:
        if not isinstance(row, dict) or row.get('unit') != 'повт':
            continue
        for item in row.get('sets') or []:
            if not isinstance(item, dict):
                continue
            kg, reps = number(item.get('kg')), number(item.get('value'))
            if kg and reps and reps.is_integer():
                yield kg, int(reps), row.get('name') or ''


def sessions(user, start, end):
    span = (start, end)
    logs = WorkoutLog.objects.filter(user=user, done_on__range=span)
    own = OwnWorkout.objects.filter(user=user, done=True, done_on__range=span)
    for log in logs.select_related('day').order_by('pk'):
        yield log, 'p', log.day.title or 'Тренировка', log.actual_minutes
    for log in own.order_by('pk'):
        name = log.title.strip() or log.get_kind_display()
        yield log, 's', name, log.minutes


def choices(user, today, label):
    start = today - timedelta(days=today.weekday() + 77)
    weeks = {}
    for log, prefix, title, minutes in sessions(user, start, today):
        date = log.done_on
        monday = date - timedelta(days=date.weekday())
        weeks.setdefault(monday, []).append(dict(
            id=prefix + str(log.pk), date=date.isoformat(), title=title,
            load=bool(minutes and log.effort), strength=any(lifts(log)),
        ))
    return [dict(date=d.isoformat(), label=label(d),
                 sessions=sorted(weeks[d], key=lambda x: x['date']))
            for d in sorted(weeks, reverse=True)]


def summary(user, start, today, params, variant, label):
    if start > today:
        return None
    selected = None
    if 'sessions' in params:
        selected = set(params['sessions'].split(','))
    hidden = params.get('hidden') == '1'
    found, rows, sets, loads = set(), {}, [], []
    for log, prefix, title, minutes in sessions(
            user, start, min(today, start + timedelta(days=6))):
        key = prefix + str(log.pk)
        if selected is not None and key not in selected:
            continue
        found.add(key)
        rows.setdefault(log.done_on, []).append('' if hidden else title)
        sets.extend(lifts(log))
        if minutes and log.effort:
            loads.append((minutes, log.effort))
    if selected is not None and selected != found:
        raise ValueError('sessions')
    if not rows:
        return None
    days = ('Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс')
    data = dict(range=label(start), count=len(found), hidden=hidden)
    if variant in (28, 29) and not sets:
        return None
    if variant == 29:
        kg, reps, name = max(sets, key=lambda s: s[:2])
        previous = prior_weight(user, start, name, reps)
        data.update(kg=kg, reps=reps, name='' if hidden else name,
                    previous=previous)
        return data
    return metrics(data, variant, rows, sets, loads, days)


def prior_weight(user, start, name, reps):
    from programs.progress import catalog, normalized

    if not name.strip():
        return None
    names = catalog()

    def movement(text):
        key = normalized(text)
        return names.get(key) or key

    target = movement(name)
    history = sessions(user, start - timedelta(days=28),
                       start - timedelta(days=1))
    return max((kg for row, *_ in history for kg, n, text in lifts(row)
                if n == reps and movement(text) == target), default=None)


def metrics(data, variant, rows, sets, loads, days):
    if variant == 26:
        data['rows'] = [dict(day=days[d.weekday()], titles=rows[d])
                        for d in sorted(rows)]
    elif variant == 27:
        if not loads:
            return None
        data.update(load=sum(m * r for m, r in loads),
                    minutes=sum(m for m, _ in loads), measured=len(loads))
    elif variant == 28:
        data.update(volume=round(sum(k * r for k, r, _ in sets), 2),
                    sets=len(sets), reps=sum(r for _, r, _ in sets))
    return data
