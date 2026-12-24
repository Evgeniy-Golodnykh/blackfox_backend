"""Actual results only. Never infer running distance from a prescription."""
import re
import unicodedata
from datetime import timedelta

from programs.models import Movement, OwnWorkout, WorkoutLog
from programs.running_results import running


def normalized(name):
    text = unicodedata.normalize('NFKC', name).casefold().replace('ё', 'е')
    return re.sub(r'[\s‐‑–—-]+', ' ', text).strip()


def catalog():
    # Exact names win. A shared alias cannot select a movement safely.
    names, aliases = {}, {}
    for key, name, synonyms in Movement.objects.values_list(
            'key', 'name', 'aliases'):
        names[normalized(name)] = name
        if key == 'back-squat':
            synonyms = [*synonyms, 'Приседания со штангой',
                        'Присед со штангой', 'Присед со штангой на спине']
        for word in [key, *synonyms]:
            token = normalized(word)
            if aliases.setdefault(token, name) != name:
                aliases[token] = None
    aliases.update(names)
    return aliases


def result(entry, title, run, minutes, names):
    meters, seconds = running(entry, run, minutes)
    lifts = []
    for row in entry.exercises or []:
        if row.get('unit') != 'повт' or not row.get('sets'):
            continue
        name = names.get(normalized(row['name'])) or row['name']
        lifts.append({'name': name, 'sets': [
            {'kg': s['kg'], 'reps': s['value']} for s in row['sets']]})
    if run or meters or lifts:
        return {'date': entry.done_on, 'title': title, 'lifts': lifts,
                'breakdown': (entry.result if meters and '\n' in entry.result
                              else ''),
                'run': bool(run or meters), 'seconds': seconds,
                'minutes': seconds / 60 if seconds else None,
                'meters': meters}
    return None


def progress(user, today, program, *, own_only=False):
    start = today - timedelta(days=today.weekday() + 49)
    filters = dict(user=user, done_on__range=(start, today))
    logs = WorkoutLog.objects.filter(**filters).select_related(
        'day__program__info').order_by('done_on', 'pk')
    if own_only and not program:
        logs = logs.none()
    if program:
        logs = logs.filter(day__program__slug=program)
    names = catalog()
    rows = []
    for log in logs:
        p = log.day.program
        sport = getattr(getattr(p, 'info', None), 'sport', '') or p.slug
        rows.append(result(log, log.day.title, sport == 'running',
                           log.actual_minutes, names))
    if not program:
        for own in OwnWorkout.objects.filter(
                **filters, done=True).order_by('done_on', 'pk'):
            rows.append(result(own, own.title or own.get_kind_display(),
                               own.kind == 'run', own.minutes, names))
    return {'start': start, 'today': today, 'rows': sorted(
        filter(None, rows), key=lambda r: r['date'])}
