"""Resolve a diary serving and resize it without deleting the original."""

import math
import re
import unicodedata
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
    key = f'meals:grams:v5:{food_id}'
    sizes = cache.get(key)
    if sizes is None:
        raw = base.call({'method': 'food.get.v2', 'food_id': food_id})
        food = (raw or {}).get('food') or {}
        servings = (food.get('servings') or {}).get('serving')
        sizes = {}
        for serving in base.listed(servings):
            units = positive(serving.get('number_of_units'))
            if not units:
                continue
            unit = str(serving.get('metric_serving_unit')).strip()
            amount = str(serving.get('metric_serving_amount') or '')
            grams = parse_mass(amount + ' ' + unit)
            if not grams:
                # Only use the description of this exact serving.
                grams = described_weight(
                    serving.get('serving_description'), units=units)
            if grams:
                sizes[str(serving.get('serving_id'))] = grams / units
        cache.set(key, sizes, 86400 if sizes else 300)
    return sizes.get(str(serving_id), 0)


# In custom servings the prefix is a count, not a second multiplier.
# "1 1/2 :custom:150s г" is already 150 g. For "3/4 x 1 порция
# (30 г)" the amount in brackets is the weight of *one* serving.
_AMOUNT = r'(?:\d+\s+)?\d+/\d+|\d+(?:[.,]\d+)?'
_MASS = re.compile(
    rf'(?P<value>{_AMOUNT})s?\s*'
    r'(?P<unit>kg|кг|mg|мг|g|grams?|г|гр|грамм(?:а|ов)?)\.?', re.I)
_COUNT = rf'^(?P<count>{_AMOUNT})s?\s*'
_TIMES = r'[xх×]\s*'
_MULTIPLE = re.compile(_COUNT + _TIMES + r'(.+)', re.I)
# Match the structure, not a dictionary of spoon/slice/package names.
_PORTION = re.compile(
    _COUNT + rf'(?:{_TIMES}1\s+)?'
    r"[^\W\d_][^\d(),:;]{0,59}?"
    r'(?:\(\s*([^()]+)\s*\)(?=\s|$)|,\s*(.+))', re.I)
_PER_UNIT = re.compile(
    r'^по\s+|(?:\s+(?:на (?:одну |1 )?(?:порцию|штуку)|кажд(?:ая|ый|ое)|'
    r'per (?:serving|piece)|each)|\s*/\s*(?:порци[яю]|шт\.?|serving))$',
    re.I)
_FRACTIONS = re.compile(r'[¼½¾⅐-⅞]')


def normalize(text):
    text = _FRACTIONS.sub(
        lambda m: ' ' + unicodedata.normalize('NFKC', m[0]), text or '')
    return ' '.join(text.replace('⁄', '/').split())


def quantity(value):
    if '/' not in value:
        return positive(value.replace(',', '.'))
    whole, _, fraction = value.rpartition(' ')
    top, bottom = map(positive, fraction.split('/'))
    return positive(whole) + top / bottom if bottom else 0


def parse_mass(text, *, prefix=False):
    text = text.strip()
    match = _MASS.match(text) if prefix else _MASS.fullmatch(text)
    if not match or (match.end() < len(text) and text[match.end()] != ' '):
        return 0
    scale = {'кг': 1000, 'kg': 1000, 'мг': .001, 'mg': .001}
    return quantity(match['value']) * scale.get(match['unit'].lower(), 1)


def described_weight(description, name='', units=0):
    body = normalize((description or '')[:512])
    prefix, custom, detail = body.partition(':custom:')
    if custom:
        body = detail.strip()
        # Some custom measures only carry the count before the marker.
        if (body[:1].isalpha() and re.fullmatch(_AMOUNT, prefix.strip())):
            body = prefix.strip() + ' ' + body
    # A product name may itself contain a pack weight.
    name = normalize(name)
    if name and body.casefold() == name.casefold():
        return 0
    if name and body.casefold().endswith(' ' + name.casefold()):
        body = body[:-len(name)].rstrip()
    return _measure_weight(body, units)


def _measure_weight(body, units):
    direct = parse_mass(body, prefix=True)
    if direct:
        return direct
    portion = _PORTION.match(body)
    # A bare measure can have its count in a separate field.
    # Never multiply an explicit count or a total in grams a second time.
    if not portion and units and body[:1].isalpha():
        portion = _PORTION.fullmatch('1 ' + body)
        count = units
    elif portion:
        count = quantity(portion['count'])
    if portion:
        # Only accept explicit per-unit qualifiers inside parentheses.
        if portion[2]:
            single = parse_mass(_PER_UNIT.sub('', portion[2].strip()))
        else:
            single = parse_mass(portion[3], prefix=True)
        return round(count * single, 2)
    multiple = _MULTIPLE.fullmatch(body)
    if multiple:
        single = parse_mass(multiple[2], prefix=True)
        return round(quantity(multiple['count']) * single, 2)
    return 0


def reference_key(user, item):
    from .diary_catalog import identifier

    food = identifier(item.get('food_id'))
    serving = identifier(item.get('serving_id'))
    if user and food and serving:
        return f'meals:unit:{user.pk}:{food}:{serving}'
    return None


def nutrients(item):
    return tuple(positive(item.get(k)) for k in
                 ('calories', 'protein', 'fat', 'carbohydrate'))


def known_weight(item, user=None):
    grams = _entry_weight(item)
    units = positive(item.get('number_of_units'))
    if not user or units <= 1 or not grams or item.get('grams'):
        return grams
    # A custom portion can contain the combined mass. Only undo a
    # duplicate multiplier with a matching single serving in this diary.
    key = reference_key(user, item)
    ref = cache.get(key) if key else None
    if ref and abs(grams / units - ref[0] * units) < .005:
        if all(abs(actual - single * units) <= tol
               for actual, single, tol in zip(
                   nutrients(item), ref[1], (1, .1, .1, .1))):
            return round(ref[0] * units, 2)
    return grams


def _entry_weight(item):
    return positive(item.get('grams')) or described_weight(
        item.get('food_entry_description'), item.get('food_entry_name'),
        positive(item.get('number_of_units')))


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


def target_units(item, grams, user=None):
    units = positive(item.get('number_of_units'))
    old = known_weight(item, user)
    size = (old / units if old and units else
            serving_size(item.get('food_id'), item.get('serving_id')))
    if not units or not size:
        raise services.BadEntryError('У этой порции нет веса в граммах.')
    result = round(grams / size, 3)
    if not result or abs(result * size - grams) > 0.5:
        raise services.BadEntryError('Такой вес недоступен для этой порции.')
    return result


def edit(session, date, entry_id, grams, user):
    from fatsecret.tools import BASE_URL

    item = find_entry(session, date, entry_id)
    units = target_units(item, grams, user)
    try:
        session.post(BASE_URL, data={
            'method': 'food_entry.edit', 'format': 'json',
            'food_entry_id': entry_id, 'number_of_units': units,
        }, timeout=12)
    except Exception:  # noqa: B902 — verify even after a timeout
        pass
    updated = find_entry(session, date, entry_id)
    actual = known_weight(updated, user)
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
        updated = edit(session, date, entry_id, grams, user)
    values = {field: base.number(updated[key])
              for key, field in diary.FIELDS.items() if key in updated}
    FoodEntry.objects.filter(user=user, date=date,
                             fatsecret_entry_id=entry_id).update(
        grams=grams, **values)
    services.refresh(user, date)
    return {'grams': grams}
