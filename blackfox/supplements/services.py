from datetime import timedelta

from supplements.models import (
    Slot, SupplementItem, SupplementLog, SupplementSettings,
)

SLOTS = [slot for slot, _ in Slot.choices]
STATS_DAYS = 7
HISTORY_DAYS = 30
DOTS_DAYS = 14
BACK_DAYS = 7  # how far back a tick can be changed
TAKEN = SupplementLog.Status.TAKEN


def settings_of(user):
    prefs, _ = SupplementSettings.objects.get_or_create(user=user)
    return prefs


def active(user):
    return SupplementItem.objects.filter(user=user,
                                         state=SupplementItem.State.ACTIVE)


def mark(items, date, status):
    """Tick (or untick, status None) the items for the date."""

    for item in items:
        if status is None:
            SupplementLog.objects.filter(item=item, date=date).delete()
        else:
            SupplementLog.objects.update_or_create(
                item=item, date=date, defaults={'status': status})


def person(user):
    if user is None:
        return None
    full = ' '.join(p for p in (user.first_name, user.last_name) if p)
    return {'username': user.username, 'name': full or user.username}


def item_data(item):
    return {
        'id': item.pk, 'code': item.code, 'name': item.name,
        'dose': item.dose, 'slot': item.slot, 'note': item.note,
        'state': item.state, 'comment': item.comment,
        'custom': item.code.startswith('custom'),
        'recommended_by': person(item.recommended_by),
    }


def day_plan(user, date):
    """[{slot, time, items: [... + status]}] — the parts of the day that
    have something to take."""

    prefs = settings_of(user)
    done = dict(SupplementLog.objects.filter(
        item__user=user, date=date).values_list('item_id', 'status'))
    items = list(active(user).select_related('recommended_by'))
    plan = []
    for slot in SLOTS:
        rows = [{**item_data(i), 'status': done.get(i.pk)}
                for i in items if i.slot == slot]
        if rows:
            plan.append({'slot': slot, 'time': prefs.time_of(slot),
                         'items': rows})
    return plan


class Ticks:
    """The active items and their ticks over the last weeks."""

    def __init__(self, user, today):
        self.today = today
        self.items = list(active(user))
        rows = SupplementLog.objects.filter(
            item__in=self.items,
            date__gte=today - timedelta(days=HISTORY_DAYS + 31),
        ).values_list('item_id', 'date', 'status')
        self.logs = {(item_id, day): value for item_id, day, value in rows}

    def due(self, day, items=None):
        return [i for i in (items or self.items)
                if i.created_at.date() <= day]

    def finished(self, day):
        """Today counts once everything of it is ticked."""

        return day < self.today or all(
            self.logs.get((i.pk, day)) for i in self.due(day))

    def share(self, days, items=None):
        expected = taken = 0
        for back in range(days):
            day = self.today - timedelta(days=back)
            if not self.finished(day):
                continue
            rows = self.due(day, items)
            expected += len(rows)
            taken += sum(self.logs.get((i.pk, day)) == TAKEN for i in rows)
        return round(100 * taken / expected) if expected else None

    def all_taken(self, day):
        rows = self.due(day)
        return bool(rows) and all(self.logs.get((i.pk, day)) == TAKEN
                                  for i in rows)

    def streak(self):
        count = 0
        day = self.today
        if not self.all_taken(day):
            day -= timedelta(days=1)
        while self.all_taken(day):
            count += 1
            day -= timedelta(days=1)
        return count

    def dot(self, day):
        """'all', 'part', 'none', or None (nothing to take / not over)."""

        rows = self.due(day)
        if not rows or not self.finished(day):
            return None
        taken = sum(self.logs.get((i.pk, day)) == TAKEN for i in rows)
        return 'all' if taken == len(rows) else 'part' if taken else 'none'


def stats(user, today):
    ticks = Ticks(user, today)
    if not ticks.items:
        return {'week_percent': None, 'streak': 0}
    return {'week_percent': ticks.share(STATS_DAYS),
            'streak': ticks.streak()}


def history(user, today):
    """For «Динамика»: the share over 30 days, the streak, a dot per day
    for the last 14 days and the share of each supplement."""

    ticks = Ticks(user, today)
    by_code = {}
    for item in ticks.items:
        by_code.setdefault(item.code, []).append(item)
    return {
        'percent': ticks.share(HISTORY_DAYS),
        'streak': ticks.streak(),
        'days': [{'date': day, 'state': ticks.dot(day),
                  'total': len(ticks.due(day)),
                  'taken': sum(ticks.logs.get((item.pk, day)) == TAKEN
                               for item in ticks.due(day))} for day in (
            today - timedelta(days=back)
            for back in range(DOTS_DAYS - 1, -1, -1))],
        'by_supplement': [
            {'code': code, 'name': items[0].name,
             'percent': ticks.share(HISTORY_DAYS, items)}
            for code, items in by_code.items()],
    }


def offers(user):
    """The coach's recommendations waiting for the client's answer."""

    return [item_data(i) for i in SupplementItem.objects.filter(
        user=user, state=SupplementItem.State.OFFERED,
    ).select_related('recommended_by')]
