"""Resolve a diary serving and resize it without deleting the original."""

import math
import re
from contextlib import closing

from django.core.cache import cache

from . import base, diary, services
from .models import FoodEntry


def positive(value):
    try:
        n = float(value)
    except (ValueError, TypeError):
        return 0
    return n if math.isfinite(n) and n > 0 else 0


def serving_size(food_id, serving_id):
    """Use only the actual serving, never the default or nearest 100 g."""
    if not (positive(food_id) and positive(serving_id)):
        return 0
    key = f'meals:grams:v2:{food_id}'
    sizes = cache.get(key)
    if sizes is None:
        raw = base.call({'method': 'food.get.v2', 'food_id': food_id})
        food = (raw or {}).get('food') or {}
        servings = (food.get('servings') or {}).get('serving')
        sizes = {}
        for serving in base.listed(servings):
            units = positive(serving.get('number_of_units'))
            unit = str(serving.get('metric_serving_unit')).strip()
            if units and _GRAM_UNIT.fullmatch(unit):
                grams = positive(serving.get('metric_serving_amount'))
                sizes[str(serving.get('serving_id'))] = grams / units
        cache.set(key, sizes, 86400)
    return sizes.get(str(serving_id), 0)


# In custom servings the prefix is a count, not a second multiplier.
# "1 1/2 :custom:150s г" is already 150 g. For "3/4 x 1 порция
# (30 г)" the amount in brackets is the weight of *one* serving.
_AMOUNT = r'(?:\d+\s+)?\d+/\d+|\d+(?:[.,]\d+)?'
_GRAM_UNIT = re.compile(r'(?:g|grams?|г|гр|грамм(?:а|ов)?)\.?', re.I)
_GRAMS = rf'(?P<grams>\d+(?:[.,]\d+)?)s?\s*{_GRAM_UNIT.pattern}(?!\w)'
_WEIGHT = re.compile(r'^' + _GRAMS, re.I)
_COUNT = rf'^(?P<count>{_AMOUNT})\s*'
_TIMES = r'[xх×]\s*'
_MULTIPLE = re.compile(_COUNT + _TIMES + _GRAMS, re.I)
_PORTION = re.compile(
    _COUNT + rf'(?:{_TIMES}1\s+)?'
    r'(?:порци\w*|servings?|шт\.?|штук\w*|pieces?|батончик\w*|bars?|'
    r'упаковк\w*|пачк\w*|брикет\w*|порц\.?|пакетик\w*)'
    r'\s*(?:(?P<bracket>\()|,)\s*' + _GRAMS + r'(?(bracket)\s*\))', re.I)


def quantity(value):
    if '/' not in value:
        return positive(value.replace(',', '.'))
    whole, _, fraction = value.rpartition(' ')
    top, bottom = map(positive, fraction.split('/'))
    return positive(whole) + top / bottom if bottom else 0


def known_weight(item):
    description = (item.get('food_entry_description') or '')[:512]
    body = description.partition(':custom:')[2] or description
    body = ' '.join(body.split())
    direct = _WEIGHT.match(body)
    if direct:
        return quantity(direct['grams'])
    portion = _MULTIPLE.match(body) or _PORTION.match(body)
    if portion:
        count = quantity(portion['count'])
        return round(count * quantity(portion['grams']), 2)
    return positive(item.get('grams'))


def weight(data):
    grams = positive(data.get('grams'))
    if not 1 <= grams <= 3000 or round(grams, 2) != grams:
        raise services.BadEntryError('Укажите вес от 1 до 3 000 г.')
    return grams


def change_local(user, pk, data):
    grams = weight(data)
    date = services.check_date(user, data.get('date'))
    with diary.local_change(user, date, local_only=services.linked(user)):
        entry = FoodEntry.objects.filter(user=user, pk=pk, date=date).first()
        if not entry or not entry.grams:
            raise services.BadEntryError('Запись не найдена.')
        if entry.fatsecret_entry_id:
            raise services.BadEntryError('Обновите дневник FatSecret.')
        ratio = grams / entry.grams
        for key in base.FIELDS:
            setattr(entry, key, round(getattr(entry, key) * ratio, 5))
        entry.grams = grams
        entry.save(update_fields=['grams', *base.FIELDS])
    return {'grams': grams}


def find_entry(session, date, entry_id):
    items = services.fatsecret_day(session, date)
    for item in items or []:
        if str(item.get('food_entry_id')) == entry_id:
            return item
    raise services.FatSecretError('Обновите дневник и проверьте запись.')


def target_units(item, grams):
    units = positive(item.get('number_of_units'))
    old = known_weight(item)
    size = (old / units if old and units else
            serving_size(item.get('food_id'), item.get('serving_id')))
    if not units or not size:
        raise services.BadEntryError('У этой порции нет веса в граммах.')
    result = round(grams / size, 3)
    if not result or abs(result * size - grams) > 0.5:
        raise services.BadEntryError('Такой вес недоступен для этой порции.')
    return result


def edit(session, date, entry_id, grams):
    from fatsecret.tools import BASE_URL

    item = find_entry(session, date, entry_id)
    units = target_units(item, grams)
    try:
        session.post(BASE_URL, data={
            'method': 'food_entry.edit', 'format': 'json',
            'food_entry_id': entry_id, 'number_of_units': units,
        }, timeout=12)
    except Exception:  # noqa: B902 — verify even after a timeout
        pass
    updated = find_entry(session, date, entry_id)
    actual = known_weight(updated)
    if ((actual and abs(actual - grams) > 0.5)
            or updated.get('serving_id') != item.get('serving_id')
            or updated.get('food_id') != item.get('food_id')
            or abs(positive(updated.get('number_of_units')) - units) > 0.0005):
        raise services.FatSecretError(
            'FatSecret не подтвердил новый вес. Обновите дневник.')
    return updated


def change_remote(user, entry_id, data):
    if not services.linked(user):
        raise services.BadEntryError('Подключите FatSecret.')
    date = services.check_date(user, data.get('date'))
    grams = weight(data)
    with closing(services.fatsecret_session(user)) as session:
        updated = edit(session, date, entry_id, grams)
    values = {field: base.number(updated[key])
              for key, field in diary.FIELDS.items() if key in updated}
    FoodEntry.objects.filter(user=user, date=date,
                             fatsecret_entry_id=entry_id).update(
        grams=grams, **values)
    services.refresh(user, date)
    return {'grams': grams}
