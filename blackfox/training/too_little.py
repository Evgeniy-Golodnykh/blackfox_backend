"""«Слишком мало»: the client eats far below the plan, or the weight goes
too fast.

A patchy diary looks the same as eating too little, so the coach gets a
reason to ask, not a verdict; the client — a soft line without numbers,
at most once a week. Health answers are neither read nor sent here.
"""

from datetime import timedelta

from training.calories import (
    MAX_PACE, MIN_WEIGHINS, PACE, direction, water_hides, weekly_weights,
)
from training.models import HintPause

DAYS = 7
LOGGED_DAYS = 5          # of the 7: fewer say nothing about the week
LOW_SHARE = 0.7
WATER_DAYS = 14          # the first two weeks of a plan: mostly water
PAUSE_DAYS = 7
HUNGRY = 4

COACH, CLIENT = HintPause.Side.COACH, HintPause.Side.CLIENT


def week_food(user, project, today):
    """The 7 days before today: {low, average, target, logged, days}."""

    from tgbot.digest import diary_by_date, has_food

    dates = [today - timedelta(i) for i in range(DAYS, 0, -1)]
    since = max(dates[0], project.start_date)
    diary = {d: e for d, e in diary_by_date(user, since, dates[-1]).items()
             if has_food(e)}
    logged = list(diary.values())
    average = target = 0
    if logged:
        average = sum(e.calories_actual for e in logged) / len(logged)
        target = sum(e.calories_target or project.target_calories
                     for e in logged) / len(logged)
    return {
        'low': len(logged) >= LOGGED_DAYS and average < target * LOW_SHARE,
        'average': round(average),
        'target': round(target),
        'logged': len(logged),
        'days': [{
            'date': d.isoformat(),
            'calories': (round(diary[d].calories_actual) if d in diary
                         else None),
        } for d in dates],
    }


def week_weight(user, project, today):
    """This week's average weight against the week before: {rate, planned,
    fast}, or None with too few weigh-ins."""

    before, now = weekly_weights(user, today)[-2:]
    if min(before['count'], now['count']) < MIN_WEIGHINS:
        return None
    losing = direction(project)
    rate = now['weight'] - before['weight']
    share = PACE[losing] / 100 if losing is not None else 0
    settled = (today - timedelta(2 * DAYS - 1) - project.start_date).days
    return {
        'rate': round(rate, 2),
        'planned': round(before['weight'] * share * (-1 if losing else 1), 2),
        'fast': bool(losing and settled >= WATER_DAYS
                     and -rate > before['weight'] * MAX_PACE[True] / 100
                     and not water_hides(user, today, rate)),
    }


def week_hunger(user, today):
    from checkins.models import DailyCheckin

    scores = list(DailyCheckin.objects.filter(
        user=user, date__gte=today - timedelta(DAYS), date__lt=today,
    ).values_list('hunger', flat=True))
    return {'strong': sum(s >= HUNGRY for s in scores), 'of': len(scores)}


def paused(project, side, today):
    return project.pauses.filter(
        side=side, since__gt=today - timedelta(PAUSE_DAYS)).first()


def pause(project, side, today, closed=True):
    HintPause.objects.update_or_create(
        project=project, side=side,
        defaults={'since': today, 'closed': closed})


def signals(user, project, today):
    """(low, fast) for «Нужно внимание»; none in the coach's pause."""

    if project is None or paused(project, COACH, today):
        return False, False
    weight = week_weight(user, project, today)
    return (week_food(user, project, today)['low'],
            bool(weight and weight['fast']))


def review(user, project, today):
    """{'state': 'quiet'} or the week in numbers, for the coach's card."""

    if not any(signals(user, project, today)):
        return {'state': 'quiet'}
    return {
        'state': 'alert',
        'food': week_food(user, project, today),
        'weight': week_weight(user, project, today),
        'hunger': week_hunger(user, today),
    }


def client_hint(user, project, today):
    """Does the client see «Вы едите меньше плана» now? The day it is first
    shown starts the week it isn't repeated in."""

    if project is None:
        return False
    shown = paused(project, CLIENT, today)
    if shown:
        return (shown.since == today and not shown.closed
                and week_food(user, project, today)['low'])
    if not week_food(user, project, today)['low']:
        return False
    pause(project, CLIENT, today, closed=False)
    return True
