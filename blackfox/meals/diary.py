"""Reconcile local dishes with a manually entered whole-day total."""

from contextlib import contextmanager

from django.contrib.auth import get_user_model
from django.db import transaction

from training.models import FoodDiary

from . import base
from .models import FoodEntry

FIELDS = {'calories': 'kcal', 'protein': 'protein', 'fat': 'fat',
          'carbohydrate': 'carbs', 'fiber': 'fiber', 'sugar': 'sugar'}


def lock_diary(user):
    # A day might not exist yet. Both writers take the same lock first.
    get_user_model().objects.select_for_update().only('pk').get(pk=user.pk)


def day_totals(entries):
    totals = dict.fromkeys(base.FIELDS, 0.0)
    for entry in entries:
        for field in base.FIELDS:
            totals[field] = round(totals[field] + getattr(entry, field), 2)
    return totals


def dishes(user, date, local_only=False):
    query = FoodEntry.objects.filter(user=user, date=date)
    if local_only:
        query = query.filter(fatsecret_entry_id='').exclude(
            base=FoodEntry.Base.FATSECRET)
    entries = list(query)
    if not entries:
        return {}
    totals = day_totals(entries)
    totals['kcal'] = round(totals['kcal'])
    return {name: totals[field] for name, field in FIELDS.items()}


def remainder(day, before):
    # Subtract the old aggregate once, before changing any dishes.
    if day is None:
        return {}
    extra = {}
    for key in FIELDS:
        value = getattr(day, key + '_actual')
        if value is not None:
            delta = round(value - before.get(key, 0), 2)
            if delta > 0 or not before:
                extra[key] = delta
    return extra


@contextmanager
def local_change(user, date, local_only=False):
    from training.manual import targets_of

    with transaction.atomic():
        lock_diary(user)
        day = FoodDiary.objects.filter(user=user, date=date).first()
        extra = remainder(day, dishes(user, date, local_only))
        yield
        after = dishes(user, date, local_only)
        if not after and not extra:
            if day:
                day.delete()
            return
        values = {key + '_actual': None for key in FIELDS}
        for key in extra.keys() | after.keys():
            values[key + '_actual'] = round(
                extra.get(key, 0) + after.get(key, 0), 2)
        values.update(targets_of(user, date))
        FoodDiary.objects.update_or_create(user=user, date=date,
                                           defaults=values)
