"""«Коррекция калорий»: is the client's weight moving at the plan's pace,
and if not — which calories to offer the coach.

Weekly averages only, never one weigh-in. The coach decides; a change
starts the next day, so today's diary isn't judged by tomorrow's norm.
Health answers are used here and never leave the server: the reply says
only that there is no offer.
"""

import math
import re
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from course.progress import local_today
from training.models import PlanChange, Project

WEEKS = 3                # weekly averages compared
MIN_WEIGHINS = 2         # in each of them
CHECK_DAYS = 14          # between changes
LATER_DAYS = 7           # «Не сейчас»
LOGGED_SHARE = 0.8       # days with food needed to trust the diary
OFF_PLAN = 0.1           # eats 10 % away from the plan
KCAL_PER_KG = 7700
MIN_GAP_KG = 0.2         # a smaller difference a week is noise
REACHED_KG = 0.5
STEP, MAX_STEP = 50, 250
MIN_FAT, MIN_CARBS = 0.66, 1.0   # g per kg of weight
FLOOR = {'female': 1200, 'male': 1500}
PACE = {True: 0.5, False: 0.25}      # losing / gaining, % a week
MAX_PACE = {True: 1.0, False: 0.5}   # faster than this is too fast
ADULT = 18
CARD_DAYS = 7            # the client's «Тренер обновил план»
NURSING = re.compile(r'беремен|кормл|кормящ|лактац|грудн|\bгв\b',
                     re.IGNORECASE)

PENDING = PlanChange.Status.PENDING
APPLIED = PlanChange.Status.APPLIED
LATER = PlanChange.Status.LATER

PLAN = ('calories', 'protein', 'fat', 'carbohydrate')


def plan_of(project):
    return {key: getattr(project, f'target_{key}') for key in PLAN}


def number(value):
    try:
        return float(str(value).replace(',', '.'))
    except ValueError:
        return None


def by_hand_only(answers):
    """Health marks, an eating disorder, pregnancy or under 18: the plan is
    changed by the coach personally."""

    from aicoach.context import careful

    age = number(answers.get('age') or '')
    details = str(answers.get('health_details') or '')
    return (careful(answers) or bool(NURSING.search(details))
            or (age is not None and age < ADULT))


def lowest(user, answers, weight):
    """Never below what the body burns at rest (as the starting plan)."""

    age, height = (number(answers.get(k) or '') for k in ('age', 'height'))
    gender = {'Мужской': 'male', 'Женский': 'female'}.get(
        answers.get('gender')) or user.gender
    floor = FLOOR.get(gender, FLOOR['male'])
    if age and height and gender in FLOOR:
        rest = (10 * weight + 6.25 * height - 5 * age
                + (5 if gender == 'male' else -161))
        return max(floor, rest)
    return floor


def option(plan, delta, weight):
    """The plan with the calories moved by `delta`; None when there's
    nothing left to take. Protein stays; a cut takes fats first, then
    carbs, a raise goes into carbs."""

    fat, carbs = plan['fat'], plan['carbohydrate']
    if delta < 0:
        spare = max(0, fat - math.ceil(MIN_FAT * weight))
        less_fat = min(spare, round(-delta / 9))
        less_carbs = max(0, round((-delta - less_fat * 9) / 4))
        if less_carbs and carbs - less_carbs < MIN_CARBS * weight:
            return None
        fat, carbs = fat - less_fat, carbs - less_carbs
    else:
        carbs += round(delta / 4)
    return {'calories': plan['calories'] + delta, 'protein': plan['protein'],
            'fat': fat, 'carbohydrate': carbs}


def options(plan, sign, weight, floor):
    found = []
    for size in range(STEP, MAX_STEP + 1, STEP):
        item = option(plan, sign * size, weight)
        if item is None or (sign < 0 and item['calories'] < floor):
            break
        found.append(item)
    return found


def weekly_weights(user, today):
    """[{start, weight, count}] — the last three weeks, oldest first."""

    from tgbot.digest import weights_by_date

    weights = weights_by_date(user, today - timedelta(7 * WEEKS - 1), today)
    rows = []
    for back in reversed(range(WEEKS)):
        start = today - timedelta(7 * back + 6)
        values = [w for d, w in weights.items()
                  if start <= d <= start + timedelta(6)]
        rows.append({
            'start': start.isoformat(),
            'weight': sum(values) / len(values) if values else None,
            'count': len(values),
        })
    return rows


def water_hides(user, today, rate):
    """The cycle hides what the weight does. Water is held in
    the second half and the first three days; the fall after it looks like
    a fast loss for the first two weeks."""

    from cycles.models import CycleSettings, PeriodEntry

    entry = PeriodEntry.objects.filter(user=user, date__lte=today).order_by(
        '-date').first()
    if entry is None:
        return False
    settings = CycleSettings.objects.filter(user=user).first()
    length = settings.cycle_length_days if settings else 28
    day = (today - entry.date).days + 1
    if day > length + 14:  # not kept up: nothing to go by
        return False
    return day <= 3 or day > length - 13 or (rate < 0 and day <= 14)


def eaten(user, since, today):
    from tgbot.digest import diary_by_date, has_food

    days = (today - since).days
    logged = [e.calories_actual for e in diary_by_date(
        user, since, today - timedelta(1)).values() if has_food(e)]
    return {'days': len(logged), 'of': days,
            'average': round(sum(logged) / len(logged)) if logged else 0}


def change_row(change):
    return {
        'calories': change.calories, 'protein': change.protein,
        'fat': change.fat, 'carbohydrate': change.carbohydrate,
        'starts_on': change.starts_on.isoformat(),
    }


def direction(project):
    """True — losing, False — gaining, None — keeping."""

    if project.target_weight == project.start_weight:
        return None
    return project.target_weight < project.start_weight


def too_early(project, changes, today):
    """The plan or its last change is too new to judge, or the coach said
    «Не сейчас»."""

    applied = [c.starts_on for c in changes if c.status == APPLIED]
    return (
        any(c.status == LATER and c.starts_on > today for c in changes)
        or (today - project.start_date).days < 7 * WEEKS - 1
        or bool(applied) and (today - max(applied)).days < CHECK_DAYS)


def pace_of(user, project, losing, today):
    """The weekly averages against the plan's pace: {weeks, now, rate,
    planned, gap, faster} — or None when the weight is on pace, at the
    target, or there's too little to tell."""

    weeks = weekly_weights(user, today)
    if any(w['count'] < MIN_WEIGHINS for w in weeks):
        return None
    first, now = weeks[0]['weight'], weeks[-1]['weight']
    left = now - project.target_weight
    if (left if losing else -left) <= REACHED_KG:
        return None
    planned = first * PACE[losing] / 100 * (-1 if losing else 1)
    rate = (now - first) / (WEEKS - 1)
    gap = rate - planned  # above zero — heavier than planned
    faster = gap < 0 if losing else gap > 0
    fine = faster and abs(rate) <= now * MAX_PACE[losing] / 100
    if abs(gap) < MIN_GAP_KG or fine or water_hides(user, today, rate):
        return None
    return {'weeks': weeks, 'now': now, 'rate': rate, 'planned': planned,
            'gap': gap, 'faster': faster}


def keeps_the_plan(food, target, cutting):
    """Away from the plan, the plan isn't what to change: more than it and
    no loss — the food first; less than it — an incomplete diary or the
    reason itself."""

    if food['days'] < LOGGED_SHARE * food['of']:
        return False
    if cutting and food['average'] > target * (1 + OFF_PLAN):
        return False
    return food['average'] >= target * (1 - OFF_PLAN)


def offer_for(user, project, changes, today):
    losing = direction(project)
    if losing is None or not project.target_calories or too_early(
            project, changes, today):
        return None

    from aicoach.context import latest_answers
    from training.too_little import week_food

    # Eats far below the plan this week: that first, not a new norm.
    if week_food(user, project, today)['low']:
        return None
    answers = latest_answers(user)
    pace = None if by_hand_only(answers) else pace_of(user, project, losing,
                                                      today)
    if pace is None:
        return None
    sign = -1 if pace['gap'] > 0 else 1
    since = max([today - timedelta(7 * WEEKS), project.start_date]
                + [c.starts_on for c in changes if c.status == APPLIED])
    food = eaten(user, since, today)
    if not keeps_the_plan(food, project.target_calories, sign < 0):
        return None
    plan, now = plan_of(project), pace['now']
    found = options(plan, sign, now, lowest(user, answers, now))
    if not found:
        return None
    size = min(MAX_STEP,
               STEP * round(abs(pace['gap']) * KCAL_PER_KG / 7 / STEP))
    first = pace['weeks'][0]['weight']
    return {
        'state': 'offer',
        'losing': losing,
        'faster': pace['faster'],
        'rate': round(pace['rate'], 2),
        'planned': round(pace['planned'], 2),
        'weeks': [{
            'start': w['start'],
            'weight': round(w['weight'], 1),
            'planned': round(first + pace['planned'] * i, 1),
        } for i, w in enumerate(pace['weeks'])],
        'plan': plan,
        'options': found,
        'proposed': min(len(found), size // STEP) - 1,
        'food': food,
        'questionnaire': bool(answers),
    }


def review(user, project, today=None):
    """{'state': …} for the coach: «offer» with the numbers, «pending» — a
    change waits for its day, «quiet» — nothing to say. Too few weigh-ins
    or a patchy diary are quiet too: «Нужно внимание» tells about them."""

    quiet = {'state': 'quiet'}
    if project is None:
        return quiet
    today = today or local_today(user)
    changes = list(project.changes.all()[:20])
    waiting = next((c for c in changes if c.status == PENDING), None)
    if waiting:
        return {'state': 'pending', 'change': change_row(waiting)}
    return offer_for(user, project, changes, today) or quiet


# ----- changing the plan ----------------------------------------------------

def new_change(project, plan, author, starts_on, status, by_hand=False,
               old=None):
    old = old or plan_of(project)
    return PlanChange.objects.create(
        project=project, author=author, starts_on=starts_on, status=status,
        by_hand=by_hand, **plan, **{f'old_{k}': old[k] for k in PLAN})


def apply_due(user=None):
    """Put the changes whose day has come into the plans."""

    rows = PlanChange.objects.filter(
        status=PENDING,
        starts_on__lte=timezone.now().date() + timedelta(1))
    if user is not None:
        rows = rows.filter(project__user=user)
    count = 0
    for pk in rows.values_list('pk', flat=True):
        with transaction.atomic():
            change = PlanChange.objects.select_for_update().filter(
                pk=pk, status=PENDING).first()
            if change is None:
                continue
            project = Project.objects.select_related('user').get(
                pk=change.project_id)
            if change.starts_on > local_today(project.user):
                continue
            fields = [f'target_{key}' for key in PLAN]
            for key in PLAN:
                setattr(project, f'target_{key}', getattr(change, key))
            project.save(update_fields=fields)
            change.status = APPLIED
            change.save(update_fields=['status'])
            count += 1
    return count


def edited_by_hand(project, old, author):
    """The coach typed other numbers into the plan: a waiting change is
    off, and the next review counts two weeks from today."""

    plan = plan_of(project)
    if plan == old:
        return
    project.changes.filter(status=PENDING).delete()
    if plan['calories'] != old['calories']:
        new_change(project, plan, author, local_today(project.user),
                   APPLIED, by_hand=True, old=old)


def targets_on(changes, date):
    """The norms a past day had, if the plan has changed since: a day
    loaded again keeps its own. `changes` — the applied ones."""

    later = [c for c in changes if c.starts_on > date]
    if not later:
        return {}
    first = min(later, key=lambda c: (c.starts_on, c.pk))
    return {f'{key}_target': getattr(first, f'old_{key}') for key in PLAN}


def card_for(user):
    """The client's «Тренер обновил план», till read or a week old."""

    today = local_today(user)
    return PlanChange.objects.filter(
        project__user=user, by_hand=False, seen_at__isnull=True,
        status__in=(PENDING, APPLIED),
        starts_on__gt=today - timedelta(CARD_DAYS)).first()
