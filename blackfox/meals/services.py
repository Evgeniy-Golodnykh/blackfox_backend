"""Saving dishes into the diary.

With FatSecret linked: a dish from its base goes into the client's
FatSecret diary under its Russian name, then that day is pulled again as
usual; anything else stays here and is added to the day on top (see
fatsecret.tools.get_fooddiary_objects). Without FatSecret: the day's
totals include dishes and the manual balance."""

import datetime as dt
import logging

from django.db import transaction

from course.progress import local_today
from meals import base, catalog, diary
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


class FatSecretError(Exception):
    """FatSecret didn't do it; the message is for the client."""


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
    raw_items = (data.get('items') or [])[:20]
    items = [clean_item(i) for i in raw_items]
    if not items:
        raise BadEntryError('Добавьте хотя бы одно блюдо.')

    # Commit the local part and its totals before contacting FatSecret.
    external = linked(user)
    with diary.local_change(user, date, local_only=external):
        entries = []
        for raw, item in zip(raw_items, items):
            catalog.remember(user, item, raw)
            entries.append(FoodEntry.objects.create(
                user=user, date=date, meal=meal, source=source, **item))
    remote = [e for e in entries
              if e.base == FoodEntry.Base.FATSECRET and e.base_id]
    if not external or not any(
            e.base == FoodEntry.Base.FATSECRET for e in entries):
        return entries, []
    to_fatsecret(user, remote)
    # With FatSecret linked its diary is the one truth: a dish of its base
    # that it didn't take isn't kept here (it would sit on top of the day
    # and in «Повторить», seen nowhere else); the client adds it again.
    failed = [e for e in entries if e.base == FoodEntry.Base.FATSECRET
              and not e.fatsecret_entry_id]
    for entry in failed:
        entry.delete()
    kept = [e for e in entries if e not in failed]
    refresh(user, date)
    return kept, [e.name for e in failed]


def fatsecret_session(user):
    from fatsecret.tools import fatsecret

    return fatsecret.get_session(token=(user.fatsecret_token,
                                        user.fatsecret_secret))


def serving_count(food, grams):
    # A 100 g serving may contain 100 grams or one portion.
    units = food.get('serving_units', 1)
    if not units > 0:
        raise base.BaseError('invalid serving units')
    return round(grams * units / food['serving_grams'], 3)


def to_fatsecret(user, entries):
    """Link each accepted dish to its FatSecret entry."""

    try:
        session = fatsecret_session(user)
    except Exception:  # noqa: B902
        return
    try:
        # All entries in this save belong to one day. A timeout can only
        # be reconciled against an id that was absent before this batch.
        before = fatsecret_day(session, entries[0].date) if entries else None
        existing = {str(i.get('food_entry_id')) for i in before or []}
        for entry in entries:
            try:
                new_id = create_remote(session, entry)
            except base.BaseError as error:
                logger.warning('FatSecret refused meal for %s: %s',
                               user.pk, error)
                continue
            except Exception as error:  # noqa: B902
                logger.warning('FatSecret create unconfirmed for %s: %s',
                               user.pk, type(error).__name__)
                new_id = ''
            if not new_id and before is not None:
                new_id = written(session, entry, existing)
            if new_id:
                existing.add(new_id)
                entry.fatsecret_entry_id = new_id
                entry.save(update_fields=['fatsecret_entry_id'])
    finally:
        session.close()


def fatsecret_day(session, date):
    """The day's entries in the client's FatSecret diary; None when
    FatSecret doesn't answer."""

    from fatsecret.tools import (
        BASE_URL, PARAMS_FOOD_DAILY, listed_entries, valid_food_day,
    )

    try:
        data = session.get(BASE_URL, params={
            **PARAMS_FOOD_DAILY, 'date': epoch_day(date)}, timeout=15).json()
    except Exception:  # noqa: B902
        return None
    if not valid_food_day(data):
        return None
    day = listed_entries(data).get('food_entries') or {}
    return day.get('food_entry') or []


def create_remote(session, entry):
    from fatsecret.tools import BASE_URL

    food = base.food_by_id(entry.base_id)
    if not food or not food.get('serving_id'):
        raise base.BaseError('no serving in grams')
    answer = session.post(BASE_URL, data={
        'method': 'food_entry.create', 'format': 'json',
        'food_id': entry.base_id,
        'food_entry_name': entry.name,
        'serving_id': food['serving_id'],
        'number_of_units': serving_count(food, entry.grams),
        'meal': FATSECRET_MEAL[entry.meal],
        'date': epoch_day(entry.date),
    }, timeout=15).json()
    return created_id(answer)


def created_id(answer):
    if answer.get('error'):
        raise base.BaseError(answer['error'].get('message', ''))
    value = answer.get('food_entry_id')
    if isinstance(value, dict):
        value = value.get('value')
    return str(value or '')


def written(session, entry, existing):
    day = fatsecret_day(session, entry.date) or []
    taken = set(FoodEntry.objects.filter(
        user=entry.user, date=entry.date).exclude(
        fatsecret_entry_id='').values_list('fatsecret_entry_id', flat=True))
    matches = []
    for item in day:
        item_id = str(item.get('food_entry_id') or '')
        if (item_id and item_id not in taken and item_id not in existing
                and item.get('meal') == MEAL_TITLE[entry.meal]
                and item.get('food_entry_name') == entry.name
                and str(item.get('food_id', entry.base_id)) == entry.base_id):
            matches.append(item_id)
    return matches[0] if len(matches) == 1 else ''


def remove_from_fatsecret(user, entry):
    """Takes the dish out of the FatSecret diary. Ours goes only once
    FatSecret's is gone: otherwise the next sync brings it back."""

    from fatsecret.tools import BASE_URL

    session = fatsecret_session(user)
    try:
        try:
            answer = session.post(BASE_URL, data={
                'method': 'food_entry.delete', 'format': 'json',
                'food_entry_id': entry.fatsecret_entry_id}, timeout=15).json()
        except Exception as error:  # noqa: B902 — checked below
            answer = {'error': {'message': type(error).__name__}}
        if isinstance(answer, dict) and answer.get('error'):
            logger.warning('FatSecret food_entry.delete for %s failed: %s',
                           user.pk, answer['error'].get('message', ''))
        day = fatsecret_day(session, entry.date)
    finally:
        session.close()
    ids = {str(item.get('food_entry_id')) for item in day or []}
    if day is None or entry.fatsecret_entry_id in ids:
        raise FatSecretError('FatSecret не удалил блюдо — попробуйте ещё '
                             'раз чуть позже.')


def delete_fatsecret_entry(user, entry_id, date):
    """A dish of the client's own FatSecret diary, added anywhere (the
    FatSecret app too): out of FatSecret, then the day here follows."""

    from fatsecret.tools import BASE_URL

    if not linked(user):
        raise FatSecretError('FatSecret не подключён.')
    session = fatsecret_session(user)
    try:
        from .portions import find_entry
        find_entry(session, date, str(entry_id))
        try:
            session.post(BASE_URL, data={
                'method': 'food_entry.delete', 'format': 'json',
                'food_entry_id': entry_id}, timeout=15)
        except Exception as error:  # noqa: B902 — checked below
            logger.warning('FatSecret food_entry.delete for %s failed: %s',
                           user.pk, type(error).__name__)
        day = fatsecret_day(session, date)
    finally:
        session.close()
    ids = {str(item.get('food_entry_id')) for item in day or []}
    if day is None or str(entry_id) in ids:
        raise FatSecretError('FatSecret не удалил блюдо — попробуйте ещё '
                             'раз чуть позже.')
    match_fatsecret(user, date, day)
    refresh(user, date)


def delete(user, entry):
    if not linked(user) or not entry.fatsecret_entry_id:
        with diary.local_change(user, entry.date, local_only=linked(user)):
            entry.delete()
        return
    remove_from_fatsecret(user, entry)
    date = entry.date
    entry.delete()
    refresh(user, date)


def refresh(user, date):
    """Refresh a linked diary after an external write."""

    from fatsecret.tools import get_fooddiary_objects

    days = (local_today(user) - date).days + 1
    try:
        with transaction.atomic():
            FoodDiary.objects.bulk_create(
                get_fooddiary_objects(user, recheck_days=max(days, 1)))
    except Exception as error:  # noqa: B902 — the nightly sync retries
        logger.warning('FatSecret refresh for %s failed: %s', user.pk,
                       type(error).__name__)


def extras(user, date):
    """The day's dishes that aren't in FatSecret's diary."""

    entries = FoodEntry.objects.filter(user=user, date=date,
                                       fatsecret_entry_id='')
    if linked(user):
        return entries.exclude(base=FoodEntry.Base.FATSECRET)
    return entries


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


def match_fatsecret(user, date, listed):
    """Brings our dishes of the day in line with FatSecret's diary as it
    is now: one deleted there goes here too; one of ours that FatSecret
    has after all (a slow answer) gets linked, not shown twice. True if
    anything changed."""

    ids = {str(item.get('food_entry_id', '')) for item in listed}
    ours = FoodEntry.objects.filter(user=user, date=date)
    gone = ours.filter(base=FoodEntry.Base.FATSECRET).exclude(
        fatsecret_entry_id='').exclude(
        fatsecret_entry_id__in=ids)
    changed = gone.exists()
    if changed:
        gone.delete()
    taken = set(ours.exclude(fatsecret_entry_id='').values_list(
        'fatsecret_entry_id', flat=True))
    for entry in ours.filter(fatsecret_entry_id='',
                             base=FoodEntry.Base.FATSECRET):
        for item in listed:
            item_id = str(item.get('food_entry_id', ''))
            if (item_id and item_id not in taken
                    and item.get('food_entry_name') == entry.name
                    and str(item.get('food_id', '')) == entry.base_id):
                entry.fatsecret_entry_id = item_id
                entry.save(update_fields=['fatsecret_entry_id'])
                taken.add(item_id)
                break
        else:
            # A dish of FatSecret's base that its diary doesn't have: left
            # from before, when such a dish was kept here.
            entry.delete()
        changed = True
    return changed


def pull_if_stale(user, days=3):
    """The last days again from FatSecret, at most every 2 minutes: what
    the client changed in FatSecret shows in the app's totals too."""

    from django.core.cache import cache
    from fatsecret.tools import get_fooddiary_objects

    if not linked(user) or not cache.add(f'meals-pulled-{user.pk}', 1, 120):
        return
    try:
        with transaction.atomic():
            FoodDiary.objects.bulk_create(
                get_fooddiary_objects(user, recheck_days=days))
    except Exception as error:  # noqa: B902 — the stored days stay
        logger.warning('FatSecret pull for %s failed: %s', user.pk,
                       type(error).__name__)


def match_recent(user, days=30, limit=6):
    """«Повторить» and the days with our dishes, checked against
    FatSecret at most once a minute."""

    from django.core.cache import cache

    key = f'meals-matched-{user.pk}'
    if not linked(user) or cache.get(key):
        return
    cache.set(key, True, 60)
    since = local_today(user) - dt.timedelta(days)
    dates = sorted(set(FoodEntry.objects.filter(
        user=user, date__gte=since).values_list('date', flat=True)),
        reverse=True)[:limit]
    if not dates:
        return
    session = fatsecret_session(user)
    changed = []
    try:
        for date in dates:
            day = fatsecret_day(session, date)
            if day is not None and match_fatsecret(user, date, day):
                changed.append(date)
    finally:
        session.close()
    if changed:
        refresh(user, min(changed))


def day_entries(user, date, listed):
    """FatSecret's entries of the day (those added in the app get their
    `bfn_id`, so they can be removed here) plus ours on top."""

    ours = {e.fatsecret_entry_id: e.id for e in FoodEntry.objects.filter(
        user=user, date=date).exclude(fatsecret_entry_id='')}
    out = []
    for item in listed:
        bfn_id = ours.get(str(item.get('food_entry_id', '')))
        out.append({**item, 'bfn_id': bfn_id} if bfn_id else item)
    # With FatSecret linked, what stays here is marked: it isn't in the
    # FatSecret app (a barcode, a label, an own dish).
    mark = {'only_bfn': True} if linked(user) else {}
    return out + [{**as_fatsecret(e), **mark} for e in extras(user, date)]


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
