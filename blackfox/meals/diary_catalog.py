"""Private references from FatSecret. Never publish personal diary names."""

import logging

from django.core.cache import cache
from django.db import DatabaseError, transaction

from . import base
from .models import DiaryProduct

logger = logging.getLogger(__name__)


def identifier(value):
    value = str(value)
    return (value if value.isascii() and value.isdigit()
            and len(value) <= 32 and int(value) else '')


def remember(user, items):
    from . import portions

    refs, names = {}, {}
    for item in items:
        food = identifier(item.get('food_id'))
        serving = identifier(item.get('serving_id'))
        if not food or not serving:
            continue
        refs[food, serving] = DiaryProduct(
            owner=user, food_id=food, serving_id=serving)
        if portions.positive(item.get('number_of_units')) == 1:
            grams = portions.known_weight(item)
            values = portions.nutrients(item)
            if grams and values[0] and any(values[1:]):
                names[portions.reference_key(user, item)] = (grams, values)
        name = item.get('food_entry_name')
        if name:
            names[f'meals:fsname:{user.pk}:{food}'] = str(name)[:120]
    if not refs:
        return
    try:
        # Keep the diary available during deployment before the migration.
        with transaction.atomic():
            DiaryProduct.objects.bulk_create(
                list(refs.values()), ignore_conflicts=True)
    except DatabaseError:
        logger.exception('Could not index diary products')
        return
    cache.set_many(names, 23 * 3600)


def search(user, query):
    from .services import linked

    if not linked(user):
        return []
    try:
        with transaction.atomic():
            ids = list(DiaryProduct.objects.filter(owner=user).order_by(
                '-pk').values_list('food_id', flat=True)[:300])
    except DatabaseError:
        logger.exception('Could not read diary products')
        return []
    keys = {f'meals:fsname:{user.pk}:{fid}': fid for fid in ids}
    names = cache.get_many(list(keys)) if keys else {}
    results = []
    for key in keys:
        name = names.get(key, '')
        if query.casefold() not in name.casefold():
            continue
        try:
            detail = base.food_by_id(keys[key])
        except base.BaseError:
            break
        if detail:
            results.append({'name': name, 'food': detail})
        if len(results) >= 3:
            break
    return results
