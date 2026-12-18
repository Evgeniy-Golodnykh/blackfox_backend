"""Saving dishes into the diary.

With FatSecret linked: a dish from its base goes into the client's
FatSecret diary under its Russian name, then that day is pulled again as
usual; anything else stays here and is added to the day on top (see
fatsecret.tools.get_fooddiary_objects). Without FatSecret: the day's
totals are summed from here."""

import datetime as dt
import logging

from django.db import transaction

from course.progress import local_today
from meals import base
from meals.models import FoodEntry, Meal, OwnFood
from training.models import FoodDiary

logger = logging.getLogger(__name__)

LOOKBACK_DAYS = 90
FATSECRET_MEAL = {Meal.BREAKFAST: 'breakfast', Meal.LUNCH: 'lunch',
                  Meal.DINNER: 'dinner', Meal.OTHER: 'other'}
# How foods_daily names the meals (FatSecret's own spelling).
MEAL_TITLE = {Meal.BREAKFAST: 'Breakfast', Meal.LUNCH: 'Lunch',
              Meal.DINNER: 'Dinner', Meal.OTHER: 'Other'}
LIMITS = {'kcal': 900, 'protein': 100, 'fat': 100, 'carbs': 100,
          'fiber': 100, 'sugar': 100}


class BadEntryError(Exception):
    """The dishes can't be saved; the message is for the client."""


def linked(user):
    return bool(user.fatsecret_token and user.fatsecret_secret)


def epoch_day(date):
    return (date - dt.date(1970, 1, 1)).days


def check_date(user, value):
    try:
        date = dt.date.fromisoformat(str(value))
    except ValueError as error:
        raise BadEntryError('Неверная дата.') from error
    today = local_today(user)
    if date > today:
        raise BadEntryError('Нельзя внести еду за будущий день.')
    if date < today - dt.timedelta(LOOKBACK_DAYS):
        raise BadEntryError('Можно внести еду только за последние 90 дней.')
    return date


def clean_item(raw):
    if not isinstance(raw, dict):
        raise BadEntryError('Пустое блюдо.')
    name = str(raw.get('name') or '').strip()[:120]
    grams = base.number(raw.get('grams'))
    if not name or not 0 < grams <= 3000:
        raise BadEntryError('У каждого блюда нужны название и граммы '
                            '(до 3 кг).')
    per100 = raw.get('per100') or {}
    values = {k: base.number(per100.get(k)) for k in base.FIELDS}
    if any(not 0 <= values[k] <= LIMITS[k] for k in base.FIELDS):
        raise BadEntryError(f'Странные числа у «{name}» — проверьте.')
    kind = raw.get('base')
    if kind not in FoodEntry.Base.values:
        kind = FoodEntry.Base.OWN
    return {
        'name': name, 'grams': grams, 'base': kind,
        'base_id': str(raw.get('base_id') or '')[:40],
        **{('kcal' if k == 'kcal' else k): round(values[k] * grams / 100, 2)
           for k in base.FIELDS},
    }


def save(user, data):
    """{date, meal, source, items} → the saved entries; FatSecret first
    where it can hold them."""

    date = check_date(user, data.get('date'))
    meal = data.get('meal')
    if meal not in Meal.values:
        raise BadEntryError('Выберите приём пищи.')
    source = data.get('source')
    if source not in FoodEntry.Source.values:
        source = FoodEntry.Source.SEARCH
    items = [clean_item(i) for i in (data.get('items') or [])[:20]]
    if not items:
        raise BadEntryError('Добавьте хотя бы одно блюдо.')
    entries = [FoodEntry.objects.create(user=user, date=date, meal=meal,
                                        source=source, **item)
               for item in items]
    missed = 0
    if linked(user):
        missed = to_fatsecret(user, entries)
    refresh(user, date)
    return entries, missed


def fatsecret_session(user):
    from fatsecret.tools import fatsecret

    return fatsecret.get_session(token=(user.fatsecret_token,
                                        user.fatsecret_secret))


def to_fatsecret(user, entries):
    """Writes the base's dishes into the FatSecret diary; how many of them
    it didn't take (those stay here, on top of the day)."""

    from fatsecret.tools import BASE_URL

    session = fatsecret_session(user)
    missed = 0
    try:
        for entry in entries:
            if entry.base != FoodEntry.Base.FATSECRET or not entry.base_id:
                continue
            try:
                food = base.food_by_id(entry.base_id)
                if not food or not food.get('serving_id'):
                    raise base.BaseError('no serving in grams')
                answer = session.post(BASE_URL, data={
                    'method': 'food_entry.create', 'format': 'json',
                    'food_id': entry.base_id,
                    'food_entry_name': entry.name,
                    'serving_id': food['serving_id'],
                    'number_of_units': round(
                        entry.grams / food['serving_grams'], 3),
                    'meal': FATSECRET_MEAL[entry.meal],
                    'date': epoch_day(entry.date),
                }, timeout=15).json()
                if answer.get('error'):
                    raise base.BaseError(answer['error'].get('message', ''))
                entry.fatsecret_entry_id = str(
                    (answer.get('food_entry_id') or {}).get('value', ''))
                entry.save(update_fields=['fatsecret_entry_id'])
            except Exception as error:  # noqa: B902 — stays here instead
                missed += 1
                logger.warning('FatSecret food_entry.create for %s failed: '
                               '%s', user.pk, error)
    finally:
        session.close()
    return missed


def delete(user, entry):
    if entry.fatsecret_entry_id and linked(user):
        from fatsecret.tools import BASE_URL

        session = fatsecret_session(user)
        try:
            session.post(BASE_URL, data={
                'method': 'food_entry.delete', 'format': 'json',
                'food_entry_id': entry.fatsecret_entry_id}, timeout=15)
        except Exception as error:  # noqa: B902
            logger.warning('FatSecret food_entry.delete for %s failed: %s',
                           user.pk, type(error).__name__)
        finally:
            session.close()
    date = entry.date
    entry.delete()
    refresh(user, date)


def refresh(user, date):
    """The day in FoodDiary again: from FatSecret (plus what stays here) or
    summed from here."""

    if linked(user):
        from fatsecret.tools import get_fooddiary_objects

        days = (local_today(user) - date).days + 1
        try:
            with transaction.atomic():
                FoodDiary.objects.bulk_create(
                    get_fooddiary_objects(user, recheck_days=max(days, 1)))
        except Exception as error:  # noqa: B902 — the nightly sync retries
            logger.warning('FatSecret refresh for %s failed: %s', user.pk,
                           type(error).__name__)
        return
    from training.manual import targets_of

    entries = FoodEntry.objects.filter(user=user, date=date)
    if not entries.exists():
        return
    totals = day_totals(entries)
    FoodDiary.objects.update_or_create(user=user, date=date, defaults={
        'calories_actual': round(totals['kcal']),
        'protein_actual': totals['protein'],
        'fat_actual': totals['fat'],
        'carbohydrate_actual': totals['carbs'],
        'fiber_actual': totals['fiber'],
        'sugar_actual': totals['sugar'],
        **targets_of(user, date),
    })


def day_totals(entries):
    totals = dict.fromkeys(base.FIELDS, 0.0)
    for entry in entries:
        for field in base.FIELDS:
            totals[field] = round(totals[field] + getattr(entry, field), 2)
    return totals


def extras(user, date):
    """The day's dishes that aren't in FatSecret's diary."""

    return FoodEntry.objects.filter(user=user, date=date,
                                    fatsecret_entry_id='')


def as_fatsecret(entry):
    """An entry in foods_daily's own shape, so the day's screen shows it."""

    return {
        'food_entry_id': f'bfn-{entry.id}',
        'bfn_id': entry.id,
        'food_entry_name': entry.name,
        'meal': MEAL_TITLE.get(entry.meal, 'Other'),
        'date_int': str(epoch_day(entry.date)),
        'grams': f'{entry.grams:g}',
        'calories': str(round(entry.kcal)),
        'protein': str(entry.protein),
        'fat': str(entry.fat),
        'carbohydrate': str(entry.carbs),
        'fiber': str(entry.fiber),
        'sugar': str(entry.sugar),
    }


def day_entries(user, date, listed):
    """FatSecret's entries of the day (those added in the app get their
    `bfn_id`, so they can be removed here) plus ours on top."""

    ours = {e.fatsecret_entry_id: e.id for e in FoodEntry.objects.filter(
        user=user, date=date).exclude(fatsecret_entry_id='')}
    out = []
    for item in listed:
        bfn_id = ours.get(str(item.get('food_entry_id', '')))
        out.append({**item, 'bfn_id': bfn_id} if bfn_id else item)
    return out + [as_fatsecret(e) for e in extras(user, date)]


def recent(user, limit=4):
    """«Повторить»: the latest meals, newest first, one per kind of meal
    and set of dishes."""

    since = local_today(user) - dt.timedelta(30)
    groups, seen = [], set()
    entries = FoodEntry.objects.filter(user=user, date__gte=since).order_by(
        '-date', '-created_at')
    by_meal = {}
    for entry in entries:
        by_meal.setdefault((entry.date, entry.meal), []).append(entry)
    for (date, meal), items in by_meal.items():
        names = tuple(sorted(e.name for e in items))
        if (meal, names) in seen:
            continue
        seen.add((meal, names))
        items = sorted(items, key=lambda e: e.created_at)
        groups.append({
            'date': date.isoformat(), 'meal': meal,
            'names': ', '.join(e.name for e in items),
            'kcal': round(sum(e.kcal for e in items)),
            'items': [{
                'name': e.name, 'grams': e.grams, 'base': e.base,
                'base_id': e.base_id,
                'per100': {k: round(getattr(e, k) * 100 / e.grams, 2)
                           for k in base.FIELDS},
            } for e in items],
        })
        if len(groups) >= limit:
            break
    return groups


def add_own(user, data):
    name = str(data.get('name') or '').strip()[:120]
    per100 = data.get('per100') or {}
    values = {k: base.number(per100.get(k))
              for k in ('kcal', 'protein', 'fat', 'carbs')}
    if not name or not 0 < values['kcal'] <= 900:
        raise BadEntryError('Нужны название и калории на 100 г.')
    food, _ = OwnFood.objects.update_or_create(user=user, name=name,
                                               defaults=values)
    return food
