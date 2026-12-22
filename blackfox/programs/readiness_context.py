"""Use accessible prescriptions and measured training data only."""
import re
from datetime import timedelta
from statistics import mean

from programs.access import day_state, personal_of
from programs.load import sessions_by_user
from programs.models import OwnWorkout, ProgramEnrollment, WorkoutLog
from programs.progress import catalog, normalized


def options_for(user, today):
    subscriptions = {e.program_id: e for e in ProgramEnrollment.objects.filter(
        user=user, left_on__isnull=True).select_related(
            'program', 'program__personal')}
    options = []
    for date, day, log in sessions_by_user([user.pk], today)[user.pk]:
        if log or day.reported_skip or not 0 <= (date - today).days <= 6:
            continue
        enrollment = subscriptions.get(day.program_id)
        if not enrollment or day_state(day.day, enrollment, today) != 'open':
            continue
        options.append((date, personal_of(day.program) is None, day))
    return sorted(options, key=lambda x: (x[1], x[0], x[2].pk))


def upcoming(user, today, selected):
    from rest_framework.exceptions import ValidationError

    for date, _, day in options_for(user, today):
        if selected is None or selected == day.pk:
            return dict(slot=day.pk, in_days=(date - today).days,
                        title=day.title,
                        text=re.sub(r'https?://\S+', '', day.base)[:3500],
                        effort=day.effort, minutes=day.minutes)
    if selected is not None:
        raise ValidationError('Обновите список тренировок.')
    return None


def average(days, key):
    values = [d[key] for d in days if d.get(key) is not None]
    if values:
        return round(mean(values), 1)
    return None


def week(days):
    total = sum(d['count'] for d in days)
    n = sum(d['measured'] for d in days)
    data = dict(count=total, measured=n, sleep=average(days, 'sleep'),
                wellbeing=average(days, 'wellbeing'),
                checkins=sum('sleep' in d for d in days),
                load=sum(d['load'] or 0 for d in days) if n else None)
    for key in ('calories', 'protein'):
        actual, target = key + '_actual', key + '_target'
        pairs = [d for d in days if d.get(target)
                 and d.get(actual) is not None]
        data[key] = dict(days=len(pairs), actual=average(pairs, actual),
                         target=average(pairs, target))
    return data


def matching(plan, logs, names):
    text = normalized(plan['title'] + ' ' + plan['text'])
    wanted = {name for alias, name in names.items()
              if name and len(alias) >= 3 and alias in text
              and re.search(r'(?<!\w)' + re.escape(alias) + r'(?!\w)', text)}
    matches = {}
    for date, exercises in sorted(logs, key=lambda row: row[0], reverse=True):
        for item in exercises or []:
            token = normalized(item.get('name', ''))
            name = names.get(token, token)
            if not name or not item.get('sets') or name in matches:
                continue
            if name in wanted or (len(token) >= 4 and token in text):
                sets = [dict(kg=s.get('kg'), value=s.get('value'))
                        for s in item['sets'][:8]]
                matches[name] = dict(date=date.isoformat(), sets=sets,
                                     unit=item.get('unit'))
    return dict(list(matches.items())[:10])


def context(user, today, days, selected=None):
    plan = upcoming(user, today, selected)
    matches = {}
    if plan:
        filters = dict(user=user, done_on__gte=today - timedelta(days=28),
                       done_on__lt=today)
        logs = list(WorkoutLog.objects.filter(**filters).values_list(
            'done_on', 'exercises'))
        logs.extend(OwnWorkout.objects.filter(
            done=True, **filters).values_list('done_on', 'exercises'))
        matches = matching(plan, logs, catalog())
    return dict(plan=plan, previous=matches,
                weeks=[week(days[i:i + 7]) for i in range(0, 28, 7)])
