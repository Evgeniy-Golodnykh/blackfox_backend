"""Share only the selected metrics, using the same provider filters as BFN."""
from datetime import timedelta

from activity.cycles import sources
from checkins.whoop_nights import night_days
from programs.models import WhoopLink

FIELDS = {
    32: ('recovery',), 33: ('minutes',), 34: ('hrv',), 35: ('resting',),
    36: ('light', 'deep', 'rem'), 37: ('minutes', 'needed'),
    38: ('efficiency', 'consistency'), 39: ('steps',), 40: ('strain',),
    41: ('kcal',), 42: ('recovery', 'strain'),
    43: ('minutes', 'recovery', 'hrv', 'resting'),
}


def readings(user, today, day=None):
    if not WhoopLink.objects.filter(user=user, member__isnull=False).exists():
        return {}
    first = today - timedelta(days=27)
    if day and not first <= day <= today:
        return {}
    start, end = day or first, day or today
    nights = night_days(user, start, end)
    _, cycles = sources(user, date__range=(start, end))
    result = {}
    for date in sorted(set(nights) | set(cycles), reverse=True):
        night = nights.get(date, {})
        row = {**night, **night.get('details', {})}
        if not row.get('needed'):
            row.pop('needed', None)
        cycle = cycles.get(date)
        if cycle:
            row.update(steps=cycle.steps, strain=cycle.strain, kcal=cycle.kcal)
        cards = {
            key: {k: row[k] for k in keys}
            for key, keys in FIELDS.items()
            if all(row.get(k) is not None for k in keys)
        }
        if cycle and cycle.partial:
            for key in (39, 40, 41, 42):
                if key in cards:
                    cards[key]['partial'] = True
        if cards:
            result[date] = cards
    return result
