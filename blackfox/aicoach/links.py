"""Descriptive within-person comparisons. Only pair matching calendar dates."""
from collections import defaultdict
from datetime import timedelta
from statistics import mean, median, pstdev

from aicoach import context, dynamics
from course.progress import zone_of

DAY = timedelta(days=1)
MIN = 5
# key, group, title, input, outcome, offset, outcome label, units
SPECS = [
    ('food', 'Сон', 'Сон и питание', 'sleep', 'food', 0,
     'калории за день', 'ккал'),
    ('hunger', 'Сон', 'Сон и голод', 'sleep', 'hunger', 0,
     'голод по чек-ину', 'из 5'),
    ('protein', 'Сон', 'Белок и голод', 'protein', 'hunger', 1,
     'голод на следующий день', 'из 5'),
    ('stress', 'Сон', 'Стресс и питание', 'stress', 'food', 0,
     'калории за день', 'ккал'),
    ('duration', 'Нагрузка', 'Нагрузка и сон', 'load', 'sleep', 1,
     'сон следующей ночью', 'мин'),
    ('recovery', 'Нагрузка', 'Нагрузка и восстановление', 'load',
     'recovery', 1, 'восстановление на следующее утро', 'п. п.'),
    ('time', 'Нагрузка', 'Время тренировки и сон', 'late', 'sleep', 1,
     'сон следующей ночью', 'мин'),
    ('training', 'Вес', 'Тренировки и изменение веса', 'trained', 'change',
     0, 'изменение веса за сутки', 'кг'),
    ('carbs', 'Вес', 'Углеводы и изменение веса', 'carbs', 'change',
     0, 'изменение веса за сутки', 'кг'),
    ('balance', 'Вес', 'Энергобаланс и вес', 'balance', 'change',
     0, 'изменение веса за сутки', 'кг'),
]
LABELS = {
    'sleep': ('Сон < 7 ч', 'Сон ≥ 7 ч'),
    'score': ('Сон 1–3 из 5', 'Сон 4–5 из 5'),
    'protein': ('Цель достигнута', 'Ниже цели'),
    'stress': ('Стресс 4–5', 'Стресс 1–3'),
    'trained': ('С тренировкой', 'Нет записи о занятии'),
    'late': ('С 18:00', 'До 18:00'),
    'load': ('Выше медианы', 'Медиана и ниже'),
    'carbs': ('Выше медианы', 'Медиана и ниже'),
    'balance': ('Дефицит', 'Баланс или избыток'),
}


def meals(rows, user, today, start):
    from checkins.models import DailyCheckin

    _, diary, eaten, burned, weights = dynamics.gather(user, today)
    for check in DailyCheckin.objects.filter(
            user=user, date__range=(start, today)):
        rows[check.date].update(score=check.sleep, hunger=check.hunger,
                                stress=check.stress)
    for d, row in rows.items():
        if weights.get(d) and weights.get(d + DAY):
            row['change'] = float(weights[d + DAY]) - float(weights[d])
        if d not in eaten or d == today:
            continue
        entry = diary[d]
        if not entry.calories_target or eaten[d] < .6 * entry.calories_target:
            continue
        row.update(food=eaten[d], carbs=entry.carbohydrate_actual)
        if entry.protein_target and entry.protein_actual is not None:
            row['protein'] = entry.protein_actual >= entry.protein_target
        if d in burned:
            row['balance'] = eaten[d] < burned[d]


def training(rows, user, start, today):
    from programs.models import OwnWorkout, WorkoutLog

    filters = dict(user=user, done_on__range=(start, today - DAY))
    daily = defaultdict(list)
    for qs, field in [(OwnWorkout.objects.filter(done=True, **filters),
                       'minutes'), (WorkoutLog.objects.filter(**filters),
                                    'actual_minutes')]:
        for d, minutes, effort in qs.values_list('done_on', field, 'effort'):
            daily[d].append(minutes * effort if minutes and effort else None)
    for d, row in rows.items():
        row['trained'] = d in daily
        if d in daily and all(daily[d]):
            row['load'] = sum(daily[d])


def monitors(rows, user, start, today, workouts):
    from activity.providers import choices
    from checkins.whoop_nights import night_days
    from programs.models import DeviceSession, WhoopLink
    from django.db.models import Q

    if not WhoopLink.objects.filter(user=user, member__isnull=False).exists():
        return
    for d, night in night_days(user, start, today).items():
        rows[d].update(sleep=night['minutes'], recovery=night['recovery'])
    if not workouts or choices(user).get('workouts', 'whoop') != 'whoop':
        return
    zone = zone_of(user)
    seen = set()
    bounds = (start, today - DAY)
    sessions = DeviceSession.objects.filter(
        Q(own__user=user, own__done=True, own__done_on__range=bounds)
        | Q(log__user=user, log__done_on__range=bounds),
        user=user, source='whoop', reviewed_at__isnull=False
    ).select_related('own', 'log').order_by('-reviewed_at', '-pk')
    for s in sessions:
        key = s.own_id, s.log_id
        d = (s.own or s.log).done_on
        end = s.ended.astimezone(zone)
        if key not in seen and end.date() == d:
            rows[d]['late'] = rows[d].get('late', False) or end.hour >= 18
        seen.add(key)


def number(value, unit, signed=False):
    digits = 1 if unit in ('из 5', 'кг', 'п. п.') else 0
    value = round(value, digits) or 0
    prefix = '+' if signed and value > 0 else ''
    return prefix + f'{value:.{digits}f}'.replace('.', ',')


def split(points, field):
    mid = median([x for x, _ in points]) if points else 0
    groups = [[], []]
    for x, y in points:
        first = {'sleep': x < 420, 'score': x <= 3,
                 'stress': x >= 4, 'load': x > mid,
                 'carbs': x > mid}.get(field, bool(x))
        groups[0 if first else 1].append(y)
    return groups, mid


def sample(rows, days, x, y, lag):
    points = [(rows[d].get(x), rows[d + DAY * lag].get(y)) for d in days]
    points = [(a, b) for a, b in points if a is not None and b is not None]
    groups, mid = split(points, x)
    return groups, mid, min(map(len, groups))


def personal(key, x, unit, diff, display):
    sleep = ('После ночей короче 7 часов' if x == 'sleep' else
             'В дни с оценкой сна от 1 до 3 из 5')
    load = 'После дней с нагрузкой выше твоей медианы'
    if key in ('training', 'carbs', 'balance'):
        first, second = {
            'training': ('после дней с тренировкой',
                         'после дней без записи о тренировке'),
            'carbs': ('при количестве углеводов выше твоей медианы',
                      'в остальные дни'),
            'balance': ('при дефиците калорий',
                        'при балансе или избытке'),
        }[key]
        return ('Среднее изменение твоего веса за сутки. '
                f'{first.capitalize()} — {display[0]}, '
                f'{second} — {display[1]}.')
    intro = {
        'food': f'{sleep} ты в среднем записываешь в дневник',
        'stress': 'В дни со стрессом 4–5 из 5 ты в среднем записываешь',
        'hunger': f'{sleep} ты в среднем оцениваешь голод',
        'protein': ('Когда ты набираешь норму белка, на следующий день '
                    'ты в среднем оцениваешь голод'),
        'duration': load,
        'time': 'Когда тренировка заканчивается в 18:00 или позже,',
        'recovery': f'{load} твоё восстановление утром в среднем',
    }[key]
    if key in ('time', 'duration'):
        intro += (' ты в среднем спишь' if unit == 'мин' else
                  ' ты в среднем оцениваешь сон следующей ночью')
    sleep_ref = ('после сна от 7 часов' if x == 'sleep' else
                 'в дни с оценкой сна 4–5 из 5')
    reference = {
        'food': sleep_ref,
        'hunger': sleep_ref,
        'stress': 'в дни со стрессом 1–3 из 5',
        'protein': 'после дней с белком ниже цели',
        'duration': 'после тренировочных дней с меньшей нагрузкой',
        'recovery': 'после тренировочных дней с меньшей нагрузкой',
        'time': 'после занятий, завершённых до 18:00',
    }[key]
    if diff in ('0', '0,0'):
        metric = next(s[6] for s in SPECS if s[0] == key)
        if key in ('duration', 'time') and unit == 'из 5':
            metric = 'оценка следующей ночи'
        return (f'{metric.capitalize()} · в твоих записях средние '
                f'почти совпадают ({display[0]} и {display[1]}).')
    up, down = {'мин': ('дольше', 'меньше'),
                'ккал': ('больше', 'меньше')}.get(unit, ('выше', 'ниже'))
    direction = down if diff.startswith('-') else up
    amount = diff.lstrip('+-')
    if unit == 'из 5':
        unit = 'балл' if amount == '1' else 'балла'
    return f'{intro} на {amount} {unit} {direction}, чем {reference}.'


def available(rows, diary, workouts):
    keys = set()
    has = {k for row in rows.values() for k, v in row.items()
           if v is not None}
    sleep = diary or 'sleep' in has
    if diary:
        keys.update(('food', 'stress', 'hunger', 'protein', 'carbs'))
        if 'balance' in has:
            keys.add('balance')
        if workouts:
            keys.add('training')
    if workouts and sleep:
        keys.add('duration')
        if 'late' in has:
            keys.add('time')
    if workouts and 'recovery' in has:
        keys.add('recovery')
    return keys


def compare(rows, days, spec):
    key, group, title, x, y, lag, _, unit = spec
    groups, mid, size = sample(rows, days, x, y, lag)
    if size < MIN and 'sleep' in (x, y):
        a, b = ('score' if f == 'sleep' else f for f in (x, y))
        alt, pivot, count = sample(rows, days, a, b, lag)
        if count > size or (not size and not any(
                row.get('sleep') is not None for row in rows.values())):
            x, y, groups, mid, size = a, b, alt, pivot, count
    if y == 'score':
        unit = 'из 5'
    result = dict(key=key, title=title, group=group, ready=size >= MIN,
                  counts=list(map(len, groups)), unit=unit,
                  labels=LABELS[x])
    why = explanation(x, y)
    if size < MIN:
        return dict(result, why=why), 0
    if x in ('load', 'carbs'):
        suffix = 'г' if x == 'carbs' else 'ед.'
        why += f' Медиана по сопоставленным дням — {mid:g} {suffix}'
    values = list(map(mean, groups))
    delta = values[0] - values[1]
    diff = number(delta, unit, True)
    scale = max(pstdev(groups[0] + groups[1]), .001)
    score = abs(delta) / scale * min(size / 12, 1)
    suffix = '%' if unit == 'п. п.' else ' ' + unit
    display = [number(v, unit, unit == 'кг') + suffix for v in values]
    body = personal(key, x, unit, diff, display)
    result.update(values=values, display=display, body=body, why=why,
                  delta=diff)
    return result, score


def explanation(x, y):
    parts = []
    for field in (x, y):
        parts.append({
            'sleep': 'Длительность сна по WHOOP в день пробуждения.',
            'score': 'Оценка сна из чек-ина по шкале 1–5.',
            'stress': 'Стресс из чек-ина за тот же день.',
            'food': 'Калории за день после пробуждения.',
            'hunger': 'Голод по чек-ину от 1 до 5.',
            'protein': 'Белок относительно цели накануне чек-ина.',
            'load': 'Нагрузка BFN за день по фактическим минутам и RPE.',
            'late': 'Время окончания привязанной тренировки WHOOP.',
            'recovery': 'Recovery по WHOOP утром после нагрузки.',
            'trained': 'Учитываем только выполненные занятия BFN.',
            'carbs': 'Углеводы по дневнику питания.',
            'balance': 'Питание минус суточный расход из выбранного '
                       'источника. Калории занятий не прибавляем.',
            'change': 'Вес на следующий день минус вес в день записи.',
        }[field])
    if {x, y} & {'food', 'protein', 'carbs', 'balance'}:
        parts.append('Исключены дни без цели и с записью менее 60% '
                     'цели по калориям.')
    return ' '.join(parts)


def report(user, today, period):
    prefs = context.prefs_of(user)
    start = today - DAY * period
    days = [start + DAY * i for i in range(period)]
    rows = {d: {} for d in days + [today]}
    workouts = prefs.use_programs and context.training()
    if prefs.use_diary:
        meals(rows, user, today, start)
    if workouts:
        training(rows, user, start, today)
    if prefs.use_devices:
        monitors(rows, user, start, today, workouts)
    results = [compare(rows, days, spec) for spec in SPECS]
    visible = available(rows, prefs.use_diary, workouts)
    for item, _ in results:
        item['available'] = item['key'] in visible
    return dict(range=f'{start:%d.%m} – {today-DAY:%d.%m}',
                items=[r for r, _ in results]), results


def meaningful(item):
    minimum = {'ккал': 100, 'из 5': .3, 'мин': 15, 'кг': .1, 'п. п.': 5}
    return abs(float(item['delta'].replace(',', '.'))) >= minimum[item['unit']]


def highlight(user, today):
    _, results = report(user, today, 28)
    candidates = [(s, r) for r, s in results if r['available']
                  and s >= .5
                  and min(r['counts']) >= 7 and meaningful(r)]
    if not candidates:
        return ''
    item = max(candidates, key=lambda pair: pair[0])[1]
    return (f"За 28 дней · {item['title']}. {item['body']} "
            "Связь не доказывает причину.")


def discussion(user, today, scope, period):
    import json
    data, _ = report(user, today, period)
    item = next(i for i in data['items'] if i['key'] == scope)
    if not item['available']:
        return '\nСравнение недоступно. Не додумывай показатели.'
    return ('\nОбсуди только это сравнение за ' + data['range']
            + '. При ready=false поясни нехватку наблюдений. '
            'Не делай выводов о причинах и не назначай изменений. '
            + json.dumps(item, ensure_ascii=False, default=str))
