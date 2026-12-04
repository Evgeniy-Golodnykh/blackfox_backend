"""Data for the picture report (tgbot/card/card.html → window.renderCard).

The contract is in the app repo, docs/telegram-bot-reports.md («Картинка-
отчёт»). Every block is optional: missing data just isn't drawn.
"""

import logging
from datetime import timedelta

from tgbot.digest import (
    burned_on, day_comment, diary_by_date, has_food, kg, plural,
    weights_by_date,
)

logger = logging.getLogger(__name__)

MEAL_NAMES = (('Breakfast', 'Завтрак'), ('Lunch', 'Обед'),
              ('Dinner', 'Ужин'), ('Other', 'Перекус'))


def logging_streak(user, date):
    """Days in a row, ending on `date`, with food logged."""

    diary = diary_by_date(user, date - timedelta(days=120), date)
    streak, day = 0, date
    while has_food(diary.get(day)):
        streak += 1
        day -= timedelta(days=1)
    return streak


def average(values):
    values = list(values)
    return round(sum(values) / len(values), 1) if values else None


def weight_block(user, date):
    """Average of the 7 days to `date` vs the 7 before, and weekly
    averages for up to 5 weeks — as in the app, not single weigh-ins."""

    weights = weights_by_date(user, date - timedelta(days=34), date)
    if not weights:
        return None
    week_start = date - timedelta(days=6)
    avg = average(w for d, w in weights.items() if d >= week_start)
    prev = average(w for d, w in weights.items()
                   if week_start - timedelta(days=7) <= d < week_start)
    points = []
    for back in range(4, -1, -1):
        start = week_start - timedelta(days=7 * back)
        value = average(w for d, w in weights.items()
                        if start <= d < start + timedelta(days=7))
        if value is not None:
            points.append({'label': start.strftime('%d.%m'),
                           'weight': value})
    if avg is None:
        return None
    block = {'avg': avg, 'points': points}
    if prev is not None:
        block['prevAvg'] = prev
    return block


def meals_for(user, date):
    """Calories per meal from FatSecret (the diary keeps only day totals).
    Empty if FatSecret isn't linked or doesn't answer."""

    return food_day(user, date)[0]


def food_day(user, date):
    """(meals, top foods) for the day from FatSecret: calories per meal,
    and the three most caloric foods. ([], []) if it doesn't answer."""

    if not (user.fatsecret_token and user.fatsecret_secret):
        return [], []
    try:
        from fatsecret.tools import (
            PARAMS_FOOD_DAILY, fatsecret, get_fatsecret_data,
        )
        session = fatsecret.get_session(
            token=(user.fatsecret_token, user.fatsecret_secret),
        )
        try:
            day = get_fatsecret_data(session, dict(PARAMS_FOOD_DAILY), date)
        finally:
            session.close()
    except Exception as err:
        logger.warning('FatSecret meals for %s failed: %s', user.pk,
                       type(err).__name__)
        return [], []
    entries = (day or {}).get('food_entry') or []
    if isinstance(entries, dict):  # FatSecret sends a lone entry bare
        entries = [entries]
    totals = {}
    foods = []
    for entry in entries:
        try:
            calories = float(entry.get('calories', 0))
        except (TypeError, ValueError):
            continue
        totals[entry.get('meal')] = totals.get(entry.get('meal'), 0) + calories
        name = str(entry.get('food_entry_name') or '').strip()
        if name and calories > 0:
            foods.append({'name': name[:40], 'calories': round(calories)})
    meals = [{'name': name, 'calories': round(totals[key])}
             for key, name in MEAL_NAMES if totals.get(key)]
    foods.sort(key=lambda f: -f['calories'])
    return meals, foods[:3]


MACROS = (('protein', 'protein'), ('fat', 'fat'),
          ('carbs', 'carbohydrate'), ('fiber', 'fiber'), ('sugar', 'sugar'))


def checkin_of(user, since, until):
    """Average sleep / wellbeing / stress / hunger (1–5) over the days, and
    how many days were checked in. None if none."""

    from checkins.models import DailyCheckin

    rows = list(DailyCheckin.objects.filter(user=user, date__gte=since,
                                            date__lte=until))
    if not rows:
        return None
    return {
        **{key: average(getattr(r, key) for r in rows) for key in (
            'sleep', 'wellbeing', 'stress', 'hunger')},
        'days': len(rows),
    }


def workouts_between(user, since, until):
    """Workouts of training programs logged in those days:
    [{"program", "title"}], newest first."""

    from programs.models import WorkoutLog

    return [{'program': log.day.program.title, 'title': log.day.title}
            for log in WorkoutLog.objects.select_related(
                'day', 'day__program').filter(
                user=user, done_on__gte=since, done_on__lte=until)]


def supplements_between(user, since, until):
    """{"taken", "due"} — supplements ticked taken vs due in those days;
    None if the client takes none."""

    from supplements.models import SupplementItem, SupplementLog

    items = list(SupplementItem.objects.filter(
        user=user, state=SupplementItem.State.ACTIVE))
    if not items:
        return None
    due = 0
    day = since
    while day <= until:
        due += sum(1 for i in items if i.created_at.date() <= day)
        day += timedelta(days=1)
    taken = SupplementLog.objects.filter(
        item__in=items, date__gte=since, date__lte=until,
        status=SupplementLog.Status.TAKEN).count()
    return {'taken': taken, 'due': due} if due else None


def macro_average(entries, field):
    values = [getattr(e, f'{field}_actual') for e in entries]
    return round(sum(values) / len(values)) if values else None


def first_name(user):
    return (user.first_name or '').strip() or None


def day_card(user, date, with_meals=True):
    entry = diary_by_date(user, date, date).get(date)
    if not has_food(entry):
        return None
    target = {
        key: value for key, value in (
            ('calories', entry.calories_target),
            ('protein', entry.protein_target),
            ('fat', entry.fat_target),
            ('carbs', entry.carbohydrate_target),
            ('fiber', entry.fiber_target),
            ('sugar', entry.sugar_target),
        ) if value
    }
    week = diary_by_date(user, date - timedelta(days=6), date)
    data = {
        'kind': 'day',
        'date': date.isoformat(),
        'name': first_name(user),
        'calories': entry.calories_actual,
        'protein': round(entry.protein_actual),
        'fat': round(entry.fat_actual),
        'carbs': round(entry.carbohydrate_actual),
        'fiber': round(entry.fiber_actual),
        'sugar': round(entry.sugar_actual),
        'target': target,
        'streak': logging_streak(user, date),
        'meals': [],
        'last7': [
            {'date': (date - timedelta(days=back)).isoformat(),
             'calories': getattr(week.get(date - timedelta(days=back)),
                                 'calories_actual', 0)}
            for back in range(6, -1, -1)
        ],
        # The coach's comment — the card puts it first.
        'note': day_comment(user, date),
    }
    if with_meals:
        data['meals'], data['topFoods'] = food_day(user, date)
    logged = [e for e in week.values() if has_food(e)]
    if len(logged) > 1:
        data['avg7'] = {'calories': macro_average(logged, 'calories'),
                        'protein': macro_average(logged, 'protein'),
                        'days': len(logged)}
    checkin = checkin_of(user, date, date)
    if checkin:
        data['checkin'] = checkin
    workouts = workouts_between(user, date, date)
    if workouts:
        data['workouts'] = workouts
    supplements = supplements_between(user, date, date)
    if supplements:
        data['supplements'] = supplements
    burned = burned_on(user, date)
    if burned:
        data['burned'] = burned
    weight = weight_block(user, date)
    if weight:
        data['weight'] = weight
    return data


def energy_of(user, logged):
    """Average eaten / burned a day and the balance over the days with
    both, or None without activity data."""

    pairs = [(e.calories_actual, burned_on(user, e.date)) for e in logged]
    pairs = [(eaten, out) for eaten, out in pairs if out]
    if not pairs:
        return None
    return {
        'eaten': round(sum(e for e, _ in pairs) / len(pairs)),
        'burned': round(sum(o for _, o in pairs) / len(pairs)),
        # Eaten minus burned over those days, kcal.
        'balance': round(sum(e - o for e, o in pairs)),
        'days': len(pairs),
    }


def week_extras(user, start, logged, target):
    """Protein days, energy and the week before, for the week card."""

    extras = {}
    if target.get('protein'):
        extras['proteinDays'] = sum(
            1 for e in logged if e.protein_actual >= 0.9 * target['protein'])
    energy = energy_of(user, logged)
    if energy:
        extras['energy'] = energy
    before = [e for e in diary_by_date(user, start - timedelta(days=7),
                                       start - timedelta(days=1)).values()
              if has_food(e)]
    if before:
        extras['prev'] = {'calories': macro_average(before, 'calories'),
                          'protein': macro_average(before, 'protein')}
    return extras


def week_card(user, monday):
    start, end = monday - timedelta(days=7), monday - timedelta(days=1)
    diary = diary_by_date(user, start, end)
    if not any(has_food(e) for e in diary.values()):
        return None
    logged = [e for e in diary.values() if has_food(e)]
    target = {}
    for key, field in (('calories', 'calories'),) + MACROS:
        values = [getattr(e, f'{field}_target') for e in logged
                  if getattr(e, f'{field}_target')]
        if values:
            target[key] = round(sum(values) / len(values))
    data = {
        'kind': 'week',
        'from': start.isoformat(),
        'to': end.isoformat(),
        'name': first_name(user),
        'target': target,
        # Averages over the days with food.
        'avg': {key: macro_average(logged, field)
                for key, field in (('calories', 'calories'),) + MACROS},
        'days': [
            {'date': (start + timedelta(days=i)).isoformat(),
             'calories': getattr(diary.get(start + timedelta(days=i)),
                                 'calories_actual', 0)}
            for i in range(7)
        ],
    }
    data.update(week_extras(user, start, logged, target))
    checkin = checkin_of(user, start, end)
    if checkin:
        data['checkin'] = checkin
    workouts = len(workouts_between(user, start, end))
    if workouts:
        data['workouts'] = workouts
    supplements = supplements_between(user, start, end)
    if supplements:
        data['supplements'] = supplements
    weight = weight_block(user, end)
    if weight:
        data['weight'] = weight
    return data


def workouts_words(n):
    return f'{n} {plural(n, "тренировка", "тренировки", "тренировок")}'


def week_in_norm(data):
    """Days with calories within ±10% of the week's target, or None
    without a target — as the picture counts them."""

    target = data.get('target', {}).get('calories')
    if not target:
        return None
    return sum(1 for day in data['days'] if day['calories']
               and abs(day['calories'] - target) <= target * 0.1)


def week_win(data):
    """«Победа недели» — the first that fits: the weight went down, 5+
    days in the norm, 3+ workouts, protein on target 5+ days, every day
    logged; else the days in the norm. Short words for the caption; the
    picture (card.html, weekWin) says the same. None if nothing to praise.
    """

    weight = data.get('weight') or {}
    delta = (weight['avg'] - weight['prevAvg']
             if 'prevAvg' in weight else None)
    in_norm = week_in_norm(data)
    workouts = data.get('workouts') or 0
    protein_days = data.get('proteinDays')
    logged = sum(1 for day in data['days'] if day['calories'])
    if delta is not None and delta <= -0.2:
        return 'weight', f'−{kg(-delta)} кг'
    if in_norm is not None and in_norm >= 5:
        return 'norm', f'{in_norm} из 7 дней в норме'
    if workouts >= 3:
        return 'workouts', workouts_words(workouts)
    if protein_days is not None and protein_days >= 5:
        return 'protein', f'белок в цели {protein_days} дн.'
    if logged == 7:
        return 'logged', '7 из 7 дней с записями'
    if in_norm:
        return 'norm', f'{in_norm} из 7 дней в норме'
    return None


def week_caption(data, period):
    """Three short lines under the Monday picture: the title, the victory,
    the rest of the week's facts."""

    lines = [f'🏆 Итоги недели · {period}']
    win = week_win(data)
    if win:
        lines.append(f'Победа недели: {win[1]}')
    facts = []
    in_norm = week_in_norm(data)
    if in_norm is not None and (not win or win[0] != 'norm'):
        facts.append(f'{in_norm} из 7 дней в норме')
    workouts = data.get('workouts') or 0
    if workouts and (not win or win[0] != 'workouts'):
        facts.append(workouts_words(workouts))
    weight = data.get('weight') or {}
    if 'prevAvg' in weight and (not win or win[0] != 'weight'):
        delta = round(weight['avg'] - weight['prevAvg'], 1)
        if delta:
            sign = '−' if delta < 0 else '+'
            facts.append(f'вес {sign}{kg(abs(delta))} кг')
    if facts:
        lines.append(' · '.join(facts))
    return '\n'.join(lines)
