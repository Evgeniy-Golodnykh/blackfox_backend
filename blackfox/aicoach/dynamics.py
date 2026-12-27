"""Динамика для Фокса: the numbers the app's «Динамика» shows, worked out
on the server so that Фокс names the same ones.

The weight model is a port of the app's `stats/weightModel.ts`, the
energy balance of `activity/energy.ts` — keep them in step: a forecast
from Фокс that differs from the one on the screen undoes trust in both.

Only rules here, no AI: `lines()` turns them into the brief's part on
the dynamics, and Фокс reads his assessment off it."""

import math
from datetime import date, timedelta

SMOOTHING = 0.1
PACE_WINDOW_DAYS = 28
PACE_HALF_LIFE_DAYS = 60
TAU = PACE_HALF_LIFE_DAYS / math.log(2)
MAX_WEEKLY_SHARE = 0.01
KCAL_PER_KG = 7700
FULL_TRUST_POINTS = 10
FULL_TRUST_SPAN_DAYS = 21
MIN_POINTS = 3
MIN_SPAN_DAYS = 7
MAX_HORIZON_DAYS = 365 * 2
STALL_KG_PER_WEEK = 0.05
FORECAST_DAYS = (30, 60, 90)
# The energy pace behind the forecast: the last 3 weeks, as on the screen.
ENERGY_PACE_DAYS = 21
# The activity history on the server goes back this far.
HISTORY_DAYS = 119
WEEKS = 8


def median(values):
    s = sorted(values)
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


# ----- weight model (stats/weightModel.ts) ----------------------------------

def smooth_trend(points):
    """[(day, kg)] oldest first → the exponentially smoothed weight; a gap
    of several days counts as that many steps."""

    out = []
    value = points[0][1] if points else 0
    prev = points[0][0] if points else None
    for x, y in points:
        gap = max(1, (x - prev).days)
        alpha = 1 if not out else 1 - (1 - SMOOTHING) ** gap
        value += alpha * (y - value)
        out.append((x, value))
        prev = x
    return out


def robust_slope(points):
    """Theil–Sen: the median of the slopes between all pairs, kg a day."""

    slopes = []
    for i, (xi, yi) in enumerate(points):
        for xj, yj in points[i + 1:]:
            if (xj - xi).days > 0:
                slopes.append((yj - yi) / (xj - xi).days)
    return median(slopes) if slopes else None


def build_model(weights, today, energy=None, target=None):
    """weights {day: kg}; energy {'per_day': kcal, 'days': n} or None.
    → {'current', 'rate' (kg a day), 'basis', 'noise', 'scale_share',
    'target'} or None."""

    points = sorted((d, w) for d, w in weights.items() if w > 0 and d <= today)
    if not points:
        return None
    trend = smooth_trend(points)
    noise = (median([abs(p[1] - t[1]) for p, t in zip(points, trend)]) * 1.5
             if len(points) > 2 else 0.5)

    recent = [p for p in points if (today - p[0]).days <= PACE_WINDOW_DAYS]
    span = (recent[-1][0] - recent[0][0]).days if recent else 0
    scale_rate = (robust_slope(recent)
                  if len(recent) >= MIN_POINTS and span >= MIN_SPAN_DAYS
                  else None)
    scale_share = 0 if scale_rate is None else (
        min(1, len(recent) / FULL_TRUST_POINTS)
        * min(1, span / FULL_TRUST_SPAN_DAYS))

    energy = energy if energy and energy['days'] >= 7 else None
    energy_rate = energy['per_day'] / KCAL_PER_KG if energy else None

    if scale_rate is not None and energy_rate is not None:
        rate = scale_share * scale_rate + (1 - scale_share) * energy_rate
        basis = 'both'
    elif scale_rate is not None:
        rate = scale_rate * (0.5 + 0.5 * scale_share)
        basis = 'scale'
    elif energy_rate is not None:
        rate, basis = energy_rate, 'energy'
    else:
        return None

    current = (median([y + scale_rate * (today - x).days for x, y in recent])
               if scale_rate is not None else trend[-1][1])
    most = current * MAX_WEEKLY_SHARE / 7
    rate = max(-most, min(most, rate))
    return {'current': current, 'rate': rate, 'basis': basis,
            'noise': noise, 'scale_share': scale_share,
            'target': target if target and target > 0 else None,
            'weigh_ins': len(recent)}


def damped_change(rate, days):
    return rate * TAU * (1 - math.exp(-days / TAU))


def clamp_to_target(model, value):
    target = model['target']
    if target is None:
        return value
    toward = (target > model['current']) - (target < model['current'])
    pace = (model['rate'] > 0) - (model['rate'] < 0)
    if toward == pace and toward != 0:
        return max(value, target) if toward < 0 else min(value, target)
    return value


def project(model, days):
    """Weight in `days` with a likely range: (kg, low, high)."""

    change = damped_change(model['rate'], days)
    y = clamp_to_target(model, model['current'] + change)
    spread = (max(0.3, model['noise'] * 0.5)
              + abs(change) * (0.25 + 0.25 * (1 - model['scale_share']))
              + 0.004 * days)
    return (y, clamp_to_target(model, y - spread),
            clamp_to_target(model, y + spread))


def goal_eta(model, today):
    """{'status': reached | insufficient | stalled | far | ok, …}."""

    if not model or model['target'] is None:
        return {'status': 'insufficient'}
    remaining = model['target'] - model['current']
    weekly = round(model['rate'] * 7, 2)
    if abs(remaining) < 0.1:
        return {'status': 'reached'}
    if (abs(model['rate'] * 7) < STALL_KG_PER_WEEK
            or (model['rate'] > 0) != (remaining > 0)):
        return {'status': 'stalled', 'weekly': weekly}
    days = math.ceil(remaining / model['rate'])
    if days > MAX_HORIZON_DAYS:
        return {'status': 'far', 'weekly': weekly}
    return {'status': 'ok', 'date': today + timedelta(days=days),
            'days': days, 'weekly': weekly}


# ----- energy balance (activity/energy.ts) ----------------------------------

def energy_total(eaten, burned, start, end):
    """Eaten − burned over [start, end], on the days that have both."""

    days = food = burn = 0
    for d, b in burned.items():
        if start <= d <= end and b > 0 and eaten.get(d):
            days += 1
            food += eaten[d]
            burn += b
    return {'days': days, 'eaten': food, 'burned': burn,
            'balance': food - burn, 'kg': (food - burn) / KCAL_PER_KG}


def energy_vs_scale(eaten, burned, weights, start, end):
    """The deficit summed into kg next to what the 7-day average weight
    did, from `start` to `end`."""

    def rolling(d):
        values = [weights[d - timedelta(days=i)] for i in range(7)
                  if weights.get(d - timedelta(days=i))]
        return sum(values) / len(values) if values else None

    since = start - timedelta(days=6)
    comparable = sum(1 for d, w in weights.items()
                     if since <= d <= end and w and w > 0) >= 2
    kcal = days = 0
    baseline = scale = None
    d = start
    while d <= end:
        if eaten.get(d) and burned.get(d):
            kcal += eaten[d] - burned[d]
            days += 1
        avg = rolling(d) if comparable else None
        if baseline is None and avg is not None:
            baseline = avg
        scale = (avg - baseline
                 if avg is not None and baseline is not None else None)
        d += timedelta(days=1)
    return {'estimate': kcal / KCAL_PER_KG, 'scale': scale, 'days': days}


def verdict(result, losing):
    """match | scale-behind | scale-ahead | too-early, and the gap in kg."""

    if result['days'] < 7 or result['scale'] is None:
        return 'too-early', 0
    gap = result['scale'] - result['estimate']
    tolerance = max(0.5, abs(result['estimate']) * 0.3)
    if abs(gap) <= tolerance:
        return 'match', abs(gap)
    behind = gap > 0 if losing else gap < 0
    return ('scale-behind' if behind else 'scale-ahead'), abs(gap)


# ----- data -----------------------------------------------------------------

def gather(user, today):
    from aicoach.context import prefs_of
    from activity.cycles import sources
    from tgbot.digest import weights_by_date
    from training.models import FoodDiary, Project

    project_row = Project.objects.filter(user=user).first()
    since = today - timedelta(days=HISTORY_DAYS)
    diary = {e.date: e for e in FoodDiary.objects.filter(
        user=user, date__gte=since, date__lte=today)}
    eaten = {d: e.calories_actual for d, e in diary.items()
             if (e.calories_actual or 0) > 0}
    burned = {}
    if prefs_of(user).use_devices:
        days, cycles = sources(user, date__range=(since, today))
        burned = {d: v for d, v in days.items() if v and v > 0
                  and not (d in cycles and cycles[d].partial)}
    else:
        from activity.models import ActivityDay
        from activity.providers import choices
        if choices(user).get('energy') not in ('off', 'whoop', 'garmin'):
            burned = dict(ActivityDay.objects.filter(
                user=user, date__range=(since, today),
                calories_burned__gt=0).values_list('date', 'calories_burned'))
    weights = weights_by_date(user, date(2000, 1, 1), today)
    return project_row, diary, eaten, burned, weights


def analyse(user, today):
    """Everything `lines` tells, as data (tests read it too)."""

    project_row, diary, eaten, burned, weights = gather(user, today)
    target = project_row.target_weight if project_row else None
    start_weight = project_row.start_weight if project_row else None
    start = project_row.start_date if project_row else None

    pace = energy_total(eaten, burned,
                        today - timedelta(days=ENERGY_PACE_DAYS - 1), today)
    energy = ({'per_day': pace['balance'] / pace['days'], 'days': pace['days']}
              if pace['days'] else None)
    model = build_model(weights, today, energy, target)

    monday = today - timedelta(days=today.weekday())
    periods = [
        ('эта неделя', energy_total(eaten, burned, monday, today)),
        ('прошлая неделя', energy_total(
            eaten, burned, monday - timedelta(days=7),
            monday - timedelta(days=1))),
        ('30 дней', energy_total(eaten, burned,
                                 today - timedelta(days=29), today)),
    ]
    vs = None
    if start:
        oldest = today - timedelta(days=HISTORY_DAYS)
        periods.append(('с начала проекта',
                        energy_total(eaten, burned, start, today)))
        vs = energy_vs_scale(eaten, burned, weights, max(start, oldest),
                             today)
    losing = (target or 0) <= (start_weight or 0)

    weeks = []
    for back in range(WEEKS - 1, -1, -1):
        first = monday - timedelta(days=7 * back)
        last = min(first + timedelta(days=6), today)
        days = [diary[d] for d in (first + timedelta(days=i)
                                   for i in range((last - first).days + 1))
                if d in diary and (diary[d].calories_actual or 0) > 0]
        week_weights = [w for d, w in weights.items() if first <= d <= last]
        energy_week = energy_total(eaten, burned, first, last)

        def avg(field, rows=days):
            values = [getattr(r, field) for r in rows]
            values = [v for v in values if v is not None
                      and (v or not field.endswith('_target'))]
            return sum(values) / len(values) if values else None

        weeks.append({
            'first': first, 'last': last, 'current': first == monday,
            'logged': len(days), 'length': (last - first).days + 1,
            'weight': (sum(week_weights) / len(week_weights)
                       if week_weights else None),
            'weigh_ins': len(week_weights),
            'calories': avg('calories_actual'),
            'calories_target': avg('calories_target'),
            'protein': avg('protein_actual'),
            'protein_target': avg('protein_target'),
            'burned': (energy_week['burned'] / energy_week['days']
                       if energy_week['days'] else None),
            'balance': (energy_week['balance'] / energy_week['days']
                        if energy_week['days'] else None),
        })
    while weeks and not weeks[0]['logged'] and weeks[0]['weight'] is None:
        weeks.pop(0)
    return {
        'model': model, 'eta': goal_eta(model, today),
        'forecast': [(d, *project(model, d)) for d in FORECAST_DAYS]
        if model else [],
        'periods': periods, 'vs': vs,
        'verdict': verdict(vs, losing) if vs else ('too-early', 0),
        'losing': losing, 'weeks': weeks, 'start': start,
        'start_weight': start_weight, 'target': target,
    }


# ----- the brief ------------------------------------------------------------

def kg(value):
    return f'{value:.1f}'.replace('.', ',').replace('-', '−')


def signed_kg(value):
    if abs(value) < 0.05:
        return '0'
    return ('−' if value < 0 else '+') + kg(abs(value))


def kcal(value):
    text = f'{abs(round(value)):,}'.replace(',', ' ')
    return ('−' if value < 0 else '+') + text if value else '0'


def short(d):
    return d.strftime('%d.%m')


BASIS = {'scale': 'весы', 'energy': 'баланс энергии (взвешиваний мало)',
         'both': 'весы и баланс энергии'}


def lines(user, today):
    a = analyse(user, today)
    return (['Динамика — те же расчёты, что на экране «Динамика» в '
             'приложении. Оценку давай по ним, а не по отдельным '
             'взвешиваниям:']
            + weight_lines(a) + goal_lines(a) + energy_lines(a)
            + week_lines(a))


def weight_lines(a):
    model = a['model']
    if model is None:
        return ['- Тренд веса пока не посчитать: мало взвешиваний и '
                'дней с расходом.']
    weekly = model['rate'] * 7
    share = abs(weekly) / model['current'] * 100
    return [
        f'- Вес по тренду сейчас {kg(model["current"])} кг; темп '
        f'{signed_kg(weekly)} кг в неделю '
        f'({kg(share)}% веса в неделю); основа: '
        f'{BASIS[model["basis"]]}; взвешиваний за 4 недели '
        f'{model["weigh_ins"]}; обычный разброс воды '
        f'±{kg(model["noise"])} кг.',
        '- Прогноз, если так и дальше: ' + '; '.join(
            f'через {d} дн. ≈ {kg(y)} кг ({kg(lo)}–{kg(hi)})'
            for d, y, lo, hi in a['forecast']) + '.',
    ]


def goal_lines(a):
    model, eta, out = a['model'], a['eta'], []
    if a['target']:
        left = (f' (осталось {signed_kg(a["target"] - model["current"])}'
                ' кг)' if model else '')
        state = {
            'reached': 'цель достигнута',
            'insufficient': 'срок пока не оценить',
            'stalled': 'при нынешнем темпе вес к цели не движется',
            'far': 'при нынешнем темпе дольше двух лет',
        }.get(eta['status'])
        if eta['status'] == 'ok':
            state = (f'при нынешнем темпе примерно к '
                     f'{eta["date"].strftime("%d.%m.%Y")} '
                     f'(~{round(eta["days"] / 7)} нед.)')
        out.append(f'- Цель {kg(a["target"])} кг{left}: {state}.')
    if a['start'] and a['start_weight'] and model:
        done = a['start_weight'] - model['current']
        whole = a['start_weight'] - (a['target'] or a['start_weight'])
        part = (f', {round(done / whole * 100)}% пути к цели'
                if whole and done * whole > 0 else '')
        out.append(f'- С начала проекта {short(a["start"])}: '
                   f'{kg(a["start_weight"])} → {kg(model["current"])} кг '
                   f'({signed_kg(model["current"] - a["start_weight"])} кг'
                   f'{part}).')
    return out


def energy_lines(a):
    out = []
    with_energy = [(label, t) for label, t in a['periods'] if t['days']]
    if with_energy:
        out.append('Баланс энергии (съедено − расход с часов/телефона, '
                   'только дни, где есть и то и другое; минус — дефицит):')
        out.append('- ' + '; '.join(
            f'{label}: {kcal(t["balance"])} ккал за {t["days"]} дн. '
            f'(≈ {signed_kg(t["kg"])} кг)' for label, t in with_energy) + '.')
    vs, (kind, gap) = a['vs'], a['verdict']
    if vs and kind != 'too-early':
        tail = {
            'match': 'сходится — весы подтверждают расчёт.',
            'scale-behind': f'весы отстают от расчёта на {kg(gap)} кг — '
                            'вероятно, не вся еда попадает в дневник, '
                            'часы завышают расход или задерживается вода.',
            'scale-ahead': f'весы опережают расчёт на {kg(gap)} кг — '
                           'часто это уходит вода, за 1–2 недели '
                           'выравнивается.',
        }[kind]
        out.append(f'- С начала проекта по расчёту '
                   f'{signed_kg(vs["estimate"])} кг, по весам (среднее за '
                   f'7 дн.) {signed_kg(vs["scale"])} кг: {tail}')
    elif with_energy:
        out.append('- Сравнить расчёт с весами пока рано: нужна неделя с '
                   'едой, расходом и взвешиваниями.')
    else:
        out.append('Расхода калорий с часов/телефона нет — баланс энергии '
                   'не посчитать.')
    return out


def week_lines(a):
    out = []
    if a['weeks']:
        out.append('По неделям (пн–вс): средний вес и изменение к '
                   'прошлой неделе; дней в дневнике; ккал и белок — '
                   'среднее за день, факт/норма; расход и баланс в день:')
        prev = None
        for w in a['weeks']:
            end = w['first'] + timedelta(days=6)
            label = (f'{short(w["first"])}–{short(end)}'
                     + (' (текущая, по сегодня)' if w['current'] else ''))
            parts = []
            if w['weight'] is not None:
                change = (f' ({signed_kg(w["weight"] - prev)})'
                          if prev is not None else '')
                parts.append(f'вес {kg(w["weight"])}{change}, '
                             f'взвешиваний {w["weigh_ins"]}')
                prev = w['weight']
            else:
                prev = None
                parts.append('без взвешиваний')
            parts.append(f'дней в дневнике {w["logged"]}/{w["length"]}')
            if w['calories'] is not None:
                norm = (f'/{w["calories_target"]:.0f}'
                        if w['calories_target'] else '')
                parts.append(f'{w["calories"]:.0f}{norm} ккал')
            if w['protein'] is not None:
                norm = (f'/{w["protein_target"]:.0f}'
                        if w['protein_target'] else '')
                parts.append(f'белок {w["protein"]:.0f}{norm} г')
            if w['burned'] is not None:
                parts.append(f'расход {w["burned"]:.0f}, баланс '
                             f'{kcal(w["balance"])}')
            out.append(f'- {label}: ' + ', '.join(parts))
    return out
