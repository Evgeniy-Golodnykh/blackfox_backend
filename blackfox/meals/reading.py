"""The AI's part: from a photo, a sentence or a label to dishes and grams.

The AI names each dish in Russian (what the client sees) and in English
(what we look up in the base) and guesses the grams; the calories always
come from the base. Every call needs the client's consent: the app asks
once and then sends it along."""

import json
import re

from django.core.cache import cache

from meals import base, catalog, diary_catalog

MAX_BYTES = 15 * 1024 * 1024
MAX_ITEMS = 8
DAY = 24 * 3600

DISH = (
    'Ответь только JSON: {"items": [{"ru": "название по-русски, как '
    'в дневнике: «Гречка отварная»", "en": "short English query for a '
    'nutrition database: «buckwheat groats cooked»", "grams": число, '
    '"sure": true|false, "options": [{"ru": "Отварная", "en": "chicken '
    'breast boiled"}], "pick": 0}], "fat": "none"|"tsp"|"tbsp"|"sauce"}. '
    'options — только если способ приготовления не виден и он меняет '
    'калории (курица, рыба, картофель): 2–3 варианта, pick — самый '
    'вероятный; иначе options пустой. grams — вес готового блюда на '
    'тарелке или из текста. sure=false, если не уверен в блюде или весе. '
    'fat — сколько масла или соуса, похоже, добавили. Калории не пиши.')

SYSTEM_PHOTO = ('MEALS_PHOTO. Ты распознаёшь еду на фото тарелки: какие '
                'блюда и сколько граммов каждого. Не больше 8 блюд; '
                'напитки — если видно. ' + DISH)
SYSTEM_TEXT = ('MEALS_TEXT. Клиент описал, что съел. Разбери на блюда и '
               'граммы; «2 яйца» — 2 штуки по ~50 г, «тост» — ~30 г, '
               '«кофе с молоком» — ~250 мл. ' + DISH)
SYSTEM_SEARCH = ('MEALS_SEARCH. Клиент ищет продукт по-русски. Предложи до '
                 '4 вариантов, что он мог иметь в виду, от самого '
                 'вероятного. Ответь только JSON: {"items": [{"ru": "Гречка '
                 'отварная", "en": "buckwheat groats cooked"}]}.')
SYSTEM_LABEL = ('MEALS_LABEL. На фото упаковка: штрихкод и/или таблица '
                'пищевой ценности. Ответь только JSON: {"barcode": "цифры '
                'под штрихкодом или null", "name": "название продукта по-'
                'русски", "per100": {"kcal": число, "protein": число, "fat": '
                'число, "carbs": число, "fiber": число, "sugar": число} или '
                'null, "pack_grams": число или null}. Числа — на 100 г, как '
                'в таблице; чего нет — 0.')

FAT = {
    'tsp': {'name': 'Масло, 1 ч. л.', 'grams': 5, 'query': 'sunflower oil'},
    'tbsp': {'name': 'Масло, 1 ст. л.', 'grams': 15, 'query': 'sunflower oil'},
    'sauce': {'name': 'Майонез, 1 ст. л.', 'grams': 15, 'query': 'mayonnaise'},
}


class ReadError(Exception):
    """Couldn't read it; the message is for the client."""


class ConsentNeededError(Exception):
    """The client hasn't agreed to send this to the AI."""


def ai_ready():
    from aicoach import coach, providers

    return bool(providers.name()) and not coach.over_budget()


def ask(user, system, content, max_tokens=2000):
    from aicoach import coach, providers

    if not ai_ready():
        raise ReadError('Распознавание сейчас недоступно — найдите продукт '
                        'поиском или внесите вручную.')
    messages = [{'role': 'user', 'content': content}]
    try:
        # Under gunicorn's 60 s per request.
        raw = coach.complete(user, 'meals', system, messages, None,
                             max_tokens=max_tokens, timeout=45)
    except providers.ProviderError as error:
        raise ReadError('Сейчас не получилось распознать — попробуйте '
                        'ещё раз или найдите продукт поиском.') from error
    match = re.search(r'\{.*\}', raw or '', re.S)
    try:
        return json.loads(match.group(0)) if match else {}
    except ValueError:
        return {}


def image(upload):
    from labs import reading as labs_reading

    if upload.size > MAX_BYTES:
        raise ReadError('Фото больше 15 МБ.')
    try:
        return labs_reading.photo_part(upload.read())
    except labs_reading.ReadError as error:
        raise ReadError(str(error)) from error


def text(value, limit=120):
    return re.sub(r'\s+', ' ', str(value or '')).strip()[:limit]


def grams(value):
    number = base.number(value)
    return min(max(round(number), 1), 3000) if number else 100


def matched(en):
    """The base's best food for an English query, or None."""

    try:
        found = base.search(en, limit=1)
    except base.BaseError:
        return None
    return found[0] if found else None


def dishes(data):
    """The AI's answer → dishes with the base's numbers."""

    out = []
    for item in (data.get('items') or [])[:MAX_ITEMS]:
        if not isinstance(item, dict) or not text(item.get('ru')):
            continue
        options = []
        for option in (item.get('options') or [])[:3]:
            if isinstance(option, dict) and text(option.get('en')):
                options.append({'ru': text(option.get('ru'), 40),
                                'food': matched(text(option.get('en')))})
        pick = item.get('pick') if isinstance(item.get('pick'), int) else 0
        pick = pick if 0 <= pick < len(options) else 0
        food = (options[pick]['food'] if options
                else matched(text(item.get('en'))))
        out.append({
            'name': text(item.get('ru')),
            'grams': grams(item.get('grams')),
            'sure': bool(item.get('sure', True)) and food is not None,
            'food': food,
            'options': options,
            'pick': pick,
        })
    if not out:
        raise ReadError('Не нашли еду — попробуйте снять ближе или '
                        'найдите продукт поиском.')
    fat = data.get('fat') if data.get('fat') in FAT else 'none'
    return {'items': out, 'fat': fat, 'fats': fats()}


def fats():
    """«На чём готовили?»: the fat choices with the base's numbers."""

    out = {}
    for key, fat in FAT.items():
        food = matched(fat['query'])
        if food:
            out[key] = {'name': fat['name'], 'grams': fat['grams'],
                        'food': food}
    return out


def from_photo(user, upload, consent):
    if not consent:
        raise ConsentNeededError
    part = image(upload)
    data = ask(user, SYSTEM_PHOTO, [{'type': 'text', 'text': 'Тарелка.'},
                                    part])
    return dishes(data)


def from_text(user, value, consent):
    value = text(value, 500)
    if not value:
        raise ReadError('Напишите, что съели.')
    if not consent:
        raise ConsentNeededError
    return dishes(ask(user, SYSTEM_TEXT, value))


def own_food(food):
    return {'id': str(food.id), 'name': food.name, 'own': True,
            'per100': {'kcal': food.kcal, 'protein': food.protein,
                       'fat': food.fat, 'carbs': food.carbs, 'fiber': 0,
                       'sugar': 0}}


def search(user, query, consent):
    """Russian query → foods with Russian names, the client's own first."""

    from meals.models import OwnFood

    query = text(query, 60)
    if len(query) < 2:
        return []
    # Matched here: SQLite's LIKE ignores the case of Latin letters only.
    own = [{'name': f.name, 'food': own_food(f)}
           for f in OwnFood.objects.filter(user=user)[:300]
           if query.lower() in f.name.lower()][:3]
    local = (own + catalog.search(user, query)
             + diary_catalog.search(user, query))
    try:
        remote = external_search(user, query, consent)
    except (ConsentNeededError, ReadError):
        if not local:
            raise
        return local
    seen = set()
    external_ids = set()
    merged = []
    for result in local + remote:
        food = result['food']
        key = (result['name'].casefold(), *(food['per100'].get(k, 0)
                                            for k in base.FIELDS))
        if not food.get('own') and not food.get('base'):
            if food['id'] in external_ids:
                continue
            external_ids.add(food['id'])
        if key not in seen:
            seen.add(key)
            merged.append(result)
    return merged


def external_search(user, query, consent):
    if not re.search(r'[а-яё]', query, re.I):
        # Latin already: straight to the base, no AI.
        try:
            foods = base.search(query)
        except base.BaseError:
            foods = []
        return [{'name': f['name'], 'food': f} for f in foods]
    if not consent:
        raise ConsentNeededError
    key = f'meals:ask:{query.lower()}'
    items = cache.get(key)
    if items is None:
        items = [i for i in (ask(user, SYSTEM_SEARCH, query, 400)
                             .get('items') or [])
                 if isinstance(i, dict) and text(i.get('en'))][:4]
        cache.set(key, items, 30 * DAY)
    found = []
    for item in items:
        food = matched(text(item.get('en')))
        if food and all(f['food']['id'] != food['id'] for f in found):
            found.append({'name': text(item.get('ru')) or food['name'],
                          'food': food})
    return found


def from_label(user, upload, consent, scanned=''):
    """A photo of a pack: by its barcode if the base knows it, else the
    numbers of its table."""

    if not consent:
        raise ConsentNeededError
    data = ask(user, SYSTEM_LABEL, [{'type': 'text', 'text': 'Упаковка.'},
                                    image(upload)], 600)
    code = re.sub(r'\D', '', str(data.get('barcode') or ''))
    if catalog.gtin(scanned):
        if catalog.gtin(code) and catalog.gtin(code) != catalog.gtin(scanned):
            raise ReadError('На фото другой штрихкод. Проверьте упаковку.')
        code = scanned
    if code:
        try:
            product = catalog.lookup(user, code)
        except base.BaseError:
            product = None
        if product:
            return product
    per100 = data.get('per100') or {}
    if not base.number(per100.get('kcal')):
        raise ReadError('Не нашли ни штрихкод, ни таблицу пищевой '
                        'ценности — снимите ближе.')
    result = {
        'id': code,
        'name': text(data.get('name')) or 'Продукт',
        'per100': {k: base.number(per100.get(k)) for k in base.FIELDS},
        'pack_grams': base.number(data.get('pack_grams')) or None,
        'base': 'label',
    }
    catalog.note_label(user, result)
    return result
