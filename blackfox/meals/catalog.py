"""Look up confirmed packages without publishing personal scans."""

import re

from django.core.cache import cache
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from . import base
from .models import FoodEntry, PackagedProduct

PACKAGES = (FoodEntry.Base.OFF, FoodEntry.Base.LABEL)


def gtin(raw):
    digits = re.sub(r'[ -]', '', str(raw or ''))
    if (len(digits) not in (8, 12, 13, 14)
            or not re.fullmatch('[0-9]+', digits)):
        return ''
    total = sum(int(d) * (3 if i % 2 else 1)
                for i, d in enumerate(reversed(digits)))
    return digits.zfill(14) if int(digits) and total % 10 == 0 else ''


def note_label(user, result):
    code = gtin(result['id'])
    if code:
        cache.set(f'meals:label:{user.pk}:{code}', result, 3600)


def source(user, item, code, values, size):
    # A client-provided "off" flag alone must never publish a card.
    if item['base'] == FoodEntry.Base.OFF:
        key = "meals:off:" + re.sub(r'[^0-9]', '', item['base_id'])
    else:
        key = f'meals:label:{user.pk}:{code}'
    original = cache.get(key)
    if (original and original['name'] == item['name']
            and all(base.number(original['per100'].get(k)) == v
                    for k, v in values.items())
            and original.get('pack_grams') == size):
        return item['base']
    return 'manual'


def plausible(product):
    v = product.per100
    macros = v['protein'] + v['carbs'] + v['fat']
    expected = 4 * macros + 5 * v['fat']
    return (0 < macros <= 101 and 0 < v['kcal'] <= 910
            and abs(expected - v['kcal']) <= max(10, expected * 0.15)
            and v['sugar'] <= v['carbs'] + 1
            and product.name.casefold() != 'продукт')


def matches(a, b):
    return (a.name.casefold() == b.name.casefold()
            and a.pack_grams == b.pack_grams
            and all(abs(a.per100[k] - b.per100[k]) <= tolerance
                    for k, tolerance in [('kcal', 3), ('protein', 0.3),
                                         ('fat', 0.3), ('carbs', 0.3)]))


def publish(product):
    if not plausible(product):
        return
    if product.source != 'off':
        # The unique owner/code constraint gives one vote per account.
        peers = PackagedProduct.objects.filter(
            barcode=product.barcode, source=product.source
        ).exclude(pk=product.pk)
        needed = 1 if product.source == 'label' else 2
        if sum(plausible(p) and matches(product, p) for p in peers) < needed:
            return
    try:
        with transaction.atomic():
            PackagedProduct.objects.filter(pk=product.pk).update(verified=True)
    except IntegrityError:
        # Another account may have published this code concurrently.
        if not PackagedProduct.objects.filter(
                barcode=product.barcode, verified=True).exists():
            raise


def remember(user, item, raw):
    if item['base'] not in PACKAGES:
        return
    code = gtin(item['base_id'])
    if not code or PackagedProduct.objects.filter(
            barcode=code, verified=True).exists():
        return
    per100 = raw.get('per100') or {}
    if 'kcal' not in per100:
        return
    values = {k: base.number(per100.get(k)) for k in base.FIELDS}
    size = base.number(raw.get('pack_grams'))
    size = size if 0 < size <= 100000 else None
    origin = source(user, item, code, values, size)
    fields = dict(name=item['name'], source=origin, per100=values,
                  pack_grams=size)
    product, created = PackagedProduct.objects.select_for_update(
    ).get_or_create(owner=user, barcode=code, defaults=fields)
    if product.verified:
        return
    if not created:
        if (product.name == item['name'] and product.per100 == values
                and product.pack_grams == size and origin == 'manual'):
            return
        fields['updated_at'] = timezone.now()
        PackagedProduct.objects.filter(pk=product.pk).update(**fields)
        product.refresh_from_db()
    publish(product)


def visible(user):
    return PackagedProduct.objects.filter(
        Q(owner=user) | Q(verified=True)).order_by('-verified', '-updated_at')


def food(product):
    return {'id': product.barcode, 'name': product.name,
            'base': 'off' if product.source == 'off' else 'label',
            'per100': product.per100,
            'pack_grams': product.pack_grams}


def lookup(user, code):
    key = gtin(code)
    product = visible(user).filter(barcode=key).first() if key else None
    if product:
        return food(product)
    answer = base.barcode(code)
    return {**answer, 'base': 'off'} if answer else None


def search(user, query):
    found = {}
    products = visible(user)
    # SQLite LIKE does not fold Cyrillic case on the local stand.
    if connection.vendor != 'sqlite' or query.isascii():
        products = products.filter(name__icontains=query)[:10]
    for product in products.iterator():
        if query.casefold() in product.name.casefold():
            found.setdefault(product.barcode, {'name': product.name,
                                               'food': food(product)})
        if len(found) == 4:
            break
    return list(found.values())
