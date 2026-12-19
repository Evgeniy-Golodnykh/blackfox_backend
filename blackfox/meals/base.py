"""Where the numbers come from: the FatSecret base (its English part — our
key has no Russian one) and Open Food Facts for barcodes.

A food here is {id, name, per100: {kcal, protein, fat, carbs, fiber,
sugar}}; the AI only names dishes and guesses grams, it never gives
calories. Without a FatSecret key (tests, the local stand) a small base of
our own answers instead."""

import re

import requests
from django.core.cache import cache

from fatsecret.tools import BASE_URL, CONSUMER_KEY, CONSUMER_SECRET

FIELDS = ('kcal', 'protein', 'fat', 'carbs', 'fiber', 'sugar')
DAY = 24 * 3600
OFF_URL = 'https://world.openfoodfacts.org/api/v2/product/{code}.json'
OFF_FIELDS = ('product_name,product_name_ru,brands,nutriments,'
              'product_quantity,product_quantity_unit')
# Open Food Facts asks every client to name itself.
OFF_AGENT = 'BFN-app/1.0 (+https://www.blackfoxnutrition.ru)'


class BaseError(Exception):
    """The base didn't answer."""


def number(value):
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return 0.0


# --- the FatSecret base --------------------------------------------------

def session():
    from rauth import OAuth1Session

    return OAuth1Session(CONSUMER_KEY, CONSUMER_SECRET)


def call(params):
    try:
        answer = session().get(BASE_URL, params={**params, 'format': 'json'},
                               timeout=15)
        data = answer.json()
    except Exception as error:  # noqa: B902 — network, not JSON
        raise BaseError(type(error).__name__) from error
    if isinstance(data, dict) and data.get('error'):
        raise BaseError(str(data['error'].get('message', '')))
    return data


def listed(value):
    if not value:
        return []
    return value if isinstance(value, list) else [value]


def words(text):
    return set(re.findall(r'[a-zа-яё]+', (text or '').lower()))


def score(food, query):
    """Generic foods first, then how many of the query's words match."""

    name = food.get('food_name', '')
    common = len(words(name) & words(query))
    generic = food.get('food_type') == 'Generic'
    per100 = 'Per 100g' in (food.get('food_description') or '')
    return (common, generic, per100, -len(name))


def search(query, limit=4):
    """The best foods of the base for an English query."""

    query = (query or '').strip().lower()[:80]
    if not query:
        return []
    if not CONSUMER_KEY:
        return fake_search(query, limit)
    key = f'meals:search:{query}'
    found = cache.get(key)
    if found is None:
        data = call({'method': 'foods.search', 'search_expression': query,
                     'max_results': 12})
        found = listed((data.get('foods') or {}).get('food'))
        cache.set(key, found, 7 * DAY)
    best = sorted(found, key=lambda f: score(f, query), reverse=True)
    out = []
    for food in best:
        detail = food_by_id(food.get('food_id'))
        if detail:
            out.append(detail)
        if len(out) >= limit:
            break
    return out


def grams_serving(servings):
    """The serving measured in grams, 100 g if there is one."""

    in_grams = [s for s in servings
                if s.get('metric_serving_unit') == 'g'
                and number(s.get('metric_serving_amount')) > 0]
    if not in_grams:
        return None
    return min(in_grams,
               key=lambda s: abs(number(s['metric_serving_amount']) - 100))


def food_by_id(food_id):
    """{id, name, per100, serving_id, serving_grams} or None."""

    if not food_id:
        return None
    if not CONSUMER_KEY:
        return FAKE_BY_ID.get(str(food_id))
    key = f'meals:food:units:{food_id}'
    food = cache.get(key)
    if food is None:
        data = call({'method': 'food.get.v2', 'food_id': food_id})
        raw = data.get('food') or {}
        serving = grams_serving(listed((raw.get('servings') or {})
                                       .get('serving')))
        food = False
        if serving:
            amount = number(serving['metric_serving_amount'])
            per100 = {
                'kcal': serving.get('calories'),
                'protein': serving.get('protein'),
                'fat': serving.get('fat'),
                'carbs': serving.get('carbohydrate'),
                'fiber': serving.get('fiber'),
                'sugar': serving.get('sugar'),
            }
            food = {
                'id': str(raw.get('food_id') or food_id),
                'name': raw.get('food_name', ''),
                'per100': {k: round(number(v) * 100 / amount, 2)
                           for k, v in per100.items()},
                'serving_id': str(serving.get('serving_id', '')),
                'serving_grams': amount,
                'serving_units': number(serving.get('number_of_units')),
            }
        cache.set(key, food, 30 * DAY)
    return food or None


# --- our own small base, when there's no FatSecret key -------------------

def _fake(food_id, name, kcal, protein, fat, carbs, fiber=0, sugar=0):
    return {'id': food_id, 'name': name, 'serving_id': f's{food_id}',
            'serving_grams': 100.0,
            'per100': {'kcal': kcal, 'protein': protein, 'fat': fat,
                       'carbs': carbs, 'fiber': fiber, 'sugar': sugar}}


FAKE = [
    _fake('1', 'Buckwheat Groats (Cooked)', 92, 3.4, 0.6, 19.9, 2.7, 0.9),
    _fake('2', 'Buckwheat Groats (Dry)', 343, 13.3, 3.4, 71.5, 10, 0),
    _fake('3', 'Soba Noodles (Cooked)', 99, 5.1, 0.1, 21.4, 0, 0.5),
    _fake('4', 'Chicken Breast (Fried)', 198, 29.5, 8.6, 0, 0, 0),
    _fake('5', 'Chicken Breast (Boiled)', 151, 28.9, 3.1, 0, 0, 0),
    _fake('6', 'Chicken Breast (Roasted)', 165, 31, 3.6, 0, 0, 0),
    _fake('7', 'Cucumber', 15, 0.7, 0.1, 3.6, 0.5, 1.7),
    _fake('8', 'Egg (Boiled)', 155, 12.6, 10.6, 1.1, 0, 1.1),
    _fake('9', 'Toast (White Bread)', 293, 9, 4, 54, 2.5, 5),
    _fake('10', 'Coffee with Milk', 40, 2, 2, 3.5, 0, 3.5),
    _fake('11', 'Oatmeal (Cooked with Water)', 71, 2.5, 1.5, 12, 1.7, 0.3),
    _fake('12', 'Banana', 89, 1.1, 0.3, 22.8, 2.6, 12.2),
    _fake('13', 'Cottage Cheese 5%', 121, 17, 5, 1.8, 0, 1.8),
    _fake('14', 'Rice (Boiled)', 130, 2.7, 0.3, 28.2, 0.4, 0.1),
    _fake('15', 'Sunflower Oil', 884, 0, 100, 0, 0, 0),
    _fake('16', 'Mayonnaise', 680, 1, 75, 0.6, 0, 0.6),
]
FAKE_BY_ID = {f['id']: f for f in FAKE}


def fake_search(query, limit):
    scored = sorted(FAKE, key=lambda f: len(words(f['name']) & words(query)),
                    reverse=True)
    return [f for f in scored if words(f['name']) & words(query)][:limit]


# --- Open Food Facts -------------------------------------------------------

def barcode(code):
    """A packaged product by its barcode: {id, name, per100, pack_grams}
    or None when the base doesn't know it."""

    code = re.sub(r'\D', '', code or '')
    if not 8 <= len(code) <= 14:
        return None
    key = f'meals:off:{code}'
    found = cache.get(key)
    if found is not None:
        return found or None
    try:
        answer = requests.get(OFF_URL.format(code=code),
                              params={'fields': OFF_FIELDS},
                              headers={'User-Agent': OFF_AGENT}, timeout=10)
        data = answer.json() if answer.status_code in (200, 404) else None
    except (requests.RequestException, ValueError) as error:
        raise BaseError(type(error).__name__) from error
    if data is None:
        raise BaseError(str(answer.status_code))
    product = data.get('product') if data.get('status') == 1 else None
    found = from_off(code, product) if product else False
    cache.set(key, found, 7 * DAY)
    return found or None


def from_off(code, product):
    nutrients = product.get('nutriments') or {}
    kcal = nutrients.get('energy-kcal_100g')
    if kcal is None and nutrients.get('energy_100g') is not None:
        kcal = number(nutrients['energy_100g']) / 4.184
    if kcal is None:
        return False
    name = (product.get('product_name_ru') or product.get('product_name')
            or '').strip()
    brand = (product.get('brands') or '').split(',')[0].strip()
    if brand and brand.lower() not in name.lower():
        name = f'{name} «{brand}»' if name else brand
    pack = None
    if (product.get('product_quantity_unit') or 'g') in ('g', 'ml'):
        pack = number(product.get('product_quantity')) or None
    return {
        'id': code,
        'name': name[:120] or 'Продукт',
        'per100': {
            'kcal': round(number(kcal), 1),
            'protein': number(nutrients.get('proteins_100g')),
            'fat': number(nutrients.get('fat_100g')),
            'carbs': number(nutrients.get('carbohydrates_100g')),
            'fiber': number(nutrients.get('fiber_100g')),
            'sugar': number(nutrients.get('sugars_100g')),
        },
        'pack_grams': pack,
    }
