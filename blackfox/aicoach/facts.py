"""Small, dated evidence shared by Fox prompts and the disclosure UI."""
from datetime import timedelta
from math import sqrt

from django.db import transaction

from aicoach.models import AiMessage, AiPlan, AiPrefs


@transaction.atomic
def invalidate(user, reset_chat=True):
    from aicoach.coach import summary_of
    from programs.models import SharedAdvice

    AiPrefs.objects.get_or_create(user=user)
    prefs = AiPrefs.objects.select_for_update().get(user=user)
    prefs.revision += 1
    prefs.save(update_fields=['revision'])
    if reset_chat:
        summary = summary_of(user)
        summary.upto = (AiMessage.objects.filter(user=user).order_by('-id')
                        .values_list('id', flat=True).first() or 0)
        summary.text = ''
        summary.save()
    AiPlan.objects.filter(user=user).delete()
    SharedAdvice.objects.filter(user=user).delete()


def devices(user, start, end, prefs):
    if not prefs.use_devices:
        return []
    from activity.cycles import sources
    from checkins.whoop_nights import night_days
    from programs.models import WhoopLink

    if not WhoopLink.objects.filter(user=user, member__isnull=False).exists():
        return []
    nights = night_days(user, start, end)
    _, cycles = sources(user, date__range=(start, end))
    result = []
    for day in sorted(set(nights) | set(cycles), reverse=True):
        night = nights.get(day, {})
        cycle = cycles.get(day)
        pairs = [('сон', night.get('minutes'), ' мин'),
                 ('HRV', night.get('hrv'), ' мс'),
                 ('восстановление', night.get('recovery'), '%'),
                 ('пульс покоя', night.get('resting'), ' уд/мин'),
                 ('Strain', getattr(cycle, 'strain', None), ''),
                 ('шаги', getattr(cycle, 'steps', None), ''),
                 ('расход', getattr(cycle, 'kcal', None), ' ккал')]
        values = [f'{name} {value}{unit}' for name, value, unit in pairs
                  if value is not None]
        if values:
            if cycle and cycle.partial:
                values.append('цикл не завершён')
            result.append(f'WHOOP · {day:%d.%m} · ' + ' · '.join(values))
    return result


def weight(user, today, period):
    from tgbot.digest import weights_by_date

    ahead = {7: 3, 30: 10, 90: 30, 180: 60}[period]
    start = today - timedelta(days=period - 1)
    rows = weights_by_date(user, start, today)
    points = [((d - today).days, float(v)) for d, v in rows.items()]
    n = len(points)
    label = f'Вес · {period} дн. · замеров {n}'
    if not n:
        return label
    avg = sum(y for x, y in points) / n
    label += f' · среднее {avg:.1f} кг'.replace(".", ",")
    if n < 3:
        return label
    center = sum(x for x, y in points) / n
    xx = sum((x - center)**2 for x, y in points)
    slope = sum((x - center) * (y - avg) for x, y in points) / xx
    residual = sum((y - avg - slope * (x - center))**2 for x, y in points)
    variance = residual / (n - 2)
    radius = 2 * sqrt(variance * (1 + 1 / n + (ahead - center)**2 / xx))
    pred = avg + slope * (ahead - center)
    if pred > 0:
        label += (f' · прогноз через {ahead} дн. {pred:.1f} кг '
                  f'({max(0, pred-radius):.1f}–{pred+radius:.1f})')
    return label.replace('.', ',').replace('дн,', 'дн.')


def nutrition(user, day):
    from training.models import FoodDiary

    row = FoodDiary.objects.filter(user=user, date=day,
                                   calories_actual__gt=0).first()
    if not row:
        return f'Питание · {day:%d.%m} · нет записей'
    parts = [f'Питание · {day:%d.%m}', f'{row.calories_actual:g} ккал']
    for key, name in [('protein', 'белка'), ('fat', 'жиров'),
                      ('carbohydrate', 'углеводов')]:
        value = getattr(row, key + '_actual')
        if value is not None:
            parts.append(f'{value:g} г {name}')
    return ' · '.join(parts)


def monitor_values(metrics):
    from math import isfinite

    def valid(key):
        value = metrics.get(key)
        return type(value) in (float, int) and isfinite(value) and value >= 0

    values = [f'{label} {metrics[k]:g}' for k, label in (
        ('avg_hr', 'пульс'), ('max_hr', 'макс.'), ('strain', 'Strain'))
        if valid(k)]
    if valid('distance_m') and metrics['distance_m']:
        values.append(f"дистанция {metrics['distance_m']:g} м")
    if valid('kcal'):
        values.append(f"расход занятия {metrics['kcal']:.0f} ккал "
                      "(не добавлять к расходу дня или балансу)")
    zones = []
    for i in range(6):
        key = f'z{i}'
        if valid(key):
            mins, sec = divmod(round(metrics[key]), 60)
            zones.append(f'Z{i} {mins}:{sec:02d}')
    if zones:
        values.append('зоны (мин:сек) ' + ', '.join(zones))
    return values


def linked(user, start, end, prefs, scope='Все'):
    """One optional monitor per completed session, never another load."""
    from django.db.models import Q
    from activity.providers import choices
    from programs.models import DeviceSession, WhoopLink

    if not prefs.use_devices or not prefs.use_programs:
        return []
    source = choices(user).get('workouts', 'whoop')
    if source != 'whoop' or not WhoopLink.objects.filter(
            user=user, member__isnull=False).exists():
        return []
    planned = Q(log__user=user, log__done_on__range=(start, end))
    own = Q(own__user=user, own__done=True, own__done_on__range=(start, end))
    if scope == 'Все':
        target = planned | own
    elif scope == 'Свои':
        target = own
    else:
        target = planned & Q(log__day__program__title=scope)
    rows = DeviceSession.objects.filter(
        target, user=user, source=source, reviewed_at__isnull=False
    ).select_related('own', 'log').order_by('-reviewed_at', '-pk')
    from course.progress import zone_of
    from programs.import_whoop import minutes
    zone = zone_of(user)
    result = {}
    for row in rows:
        day = (row.own or row.log).done_on
        values = monitor_values(row.metrics)
        if values:
            clock = row.started.astimezone(zone).strftime('%H:%M')
            result.setdefault((row.own_id, row.log_id),
                              f'WHOOP · {day:%d.%m} {clock} · '
                              f'{minutes(row)} мин · ' + ' · '.join(values))
    return list(result.values())[:21]


def sessions(user, today, prefs):
    from programs.models import OwnWorkout
    from aicoach import context

    rows = context.workout_lines(user, today)
    rows += ['План на сегодня · ' + p.get_kind_display()
             for p in OwnWorkout.objects.filter(
                 user=user, done_on=today, done=False)]
    rows += linked(user, today - timedelta(days=6), today, prefs)
    return rows
