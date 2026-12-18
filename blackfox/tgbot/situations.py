"""What stands out in a client's last week, for the fact to fit it.

`situations(user, today)` gives (topic, reason) pairs, most important
first; the reason is the line under the fact's title, on what we saw.
The week is the 7 days before today: today is still being eaten."""

from datetime import timedelta

# A week counts with this many days in the diary; with fewer (but some),
# the tips on counting.
LOGGED_DAYS = 4
# How far off the norm stands out.
PROTEIN_SHORT = 0.8
CALORIES_OVER = 1.1
SUGAR_OVER = 1.3
FIBER_SHORT = 0.7
# The latest weigh-in this much above the week before it: water.
WEIGHT_JUMP = 0.7
# Losing, and the average weight moved less than this in two weeks.
PLATEAU = 0.2
# Check-in days with a bad score, as in the app's «Самочувствие за неделю».
BAD_DAYS = 3
# Gaining, and eating under this share of the norm: the main risk.
GAIN_SHORT = 0.9
# Losing faster than this share of the weight a week (two weeks' average).
FAST_LOSS = 0.01


def kg(value):
    return f'{value:.1f}'.replace('.', ',')


def average(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def goal(user):
    from training.goals import goal_of
    from training.models import Project

    return goal_of(Project.objects.filter(user=user).first())


def diary_reasons(user, today):
    from training.goals import GAIN
    from training.models import FoodDiary

    days = list(FoodDiary.objects.filter(
        user=user, date__gte=today - timedelta(days=7), date__lt=today,
        calories_actual__gt=0,
    ))
    if not days:
        return []
    if len(days) < LOGGED_DAYS:
        return [('counting', f'В дневнике за неделю {len(days)} дн. из 7 — '
                             'вот что помогает считать проще и точнее.')]

    def avg(field):
        return average(getattr(d, field) or 0 for d in days)

    reasons = []
    protein, protein_norm = avg('protein_actual'), avg('protein_target')
    if protein_norm and protein < protein_norm * PROTEIN_SHORT:
        reasons.append(('protein', f'За неделю белка в среднем '
                                   f'{protein:.0f} г в день при норме '
                                   f'{protein_norm:.0f} г.'))
    calories, calories_norm = avg('calories_actual'), avg('calories_target')
    gaining = goal(user) == GAIN
    if gaining and calories_norm and calories < calories_norm * GAIN_SHORT:
        reasons.insert(0, ('gain', f'За неделю в среднем {calories:.0f} '
                                   f'ккал в день при норме '
                                   f'{calories_norm:.0f} — на наборе '
                                   f'важно добирать.'))
    if (not gaining and calories_norm
            and calories > calories_norm * CALORIES_OVER):
        reasons.append(('calories', f'За неделю в среднем {calories:.0f} '
                                    f'ккал в день при норме '
                                    f'{calories_norm:.0f}.'))
    sugar, sugar_norm = avg('sugar_actual'), avg('sugar_target')
    if sugar_norm and sugar > sugar_norm * SUGAR_OVER:
        reasons.append(('carbs', f'Сахара за неделю в среднем {sugar:.0f} г '
                                 f'в день при норме {sugar_norm:.0f} г.'))
    fiber, fiber_norm = avg('fiber_actual'), avg('fiber_target')
    if fiber_norm and fiber < fiber_norm * FIBER_SHORT:
        reasons.append(('fiber', f'Клетчатки за неделю в среднем '
                                 f'{fiber:.0f} г в день при норме '
                                 f'{fiber_norm:.0f} г.'))
    return reasons


def weight_reasons(user, today):
    from tgbot.digest import weights_by_date
    from training.models import Project

    weights = weights_by_date(user, today - timedelta(days=21), today)
    if not weights:
        return []
    reasons = []
    latest_day = max(weights)
    before = average(w for d, w in weights.items()
                     if latest_day - timedelta(days=7) <= d < latest_day)
    if (latest_day >= today - timedelta(days=2) and before is not None
            and weights[latest_day] - before >= WEIGHT_JUMP):
        jump = weights[latest_day] - before
        reasons.append(('weight', f'Вес на {kg(jump)} кг выше среднего за '
                                  f'неделю — почти наверняка это вода, а '
                                  f'не жир.'))
    project = Project.objects.filter(user=user).first()
    from training.goals import LOSE, goal_of

    losing = project is not None and goal_of(project) == LOSE
    recent = [w for d, w in weights.items() if d >= today - timedelta(days=7)]
    earlier = [w for d, w in weights.items() if d < today - timedelta(days=14)]
    if losing and len(recent) >= 3 and len(earlier) >= 3:
        now, then = average(recent), average(earlier)
        if then - now > then * FAST_LOSS * 2:
            reasons.append(('pace', f'Вес уходит быстрее 1 % в неделю: '
                                    f'{kg(then - now)} кг за две недели. '
                                    f'Так легко потерять мышцы.'))
        elif then - now < PLATEAU:
            reasons.append(('plateau', f'Вес третью неделю около '
                                       f'{kg(now)} кг.'))
    return reasons


def checkin_reasons(user, today):
    from checkins.models import DailyCheckin

    days = list(DailyCheckin.objects.filter(
        user=user, date__gte=today - timedelta(days=7), date__lt=today))
    reasons = []
    poor_sleep = sum(1 for c in days if c.sleep <= 2)
    if poor_sleep >= BAD_DAYS:
        reasons.append(('sleep', f'Плохой сон {poor_sleep} дн. из '
                                 f'{len(days)} по вашим отметкам.'))
    stress = sum(1 for c in days if c.stress >= 4)
    if stress >= BAD_DAYS:
        reasons.append(('habits', f'Высокий стресс {stress} дн. из '
                                  f'{len(days)} по вашим отметкам.'))
    hungry = sum(1 for c in days if c.hunger >= 4)
    if hungry >= BAD_DAYS:
        reasons.append(('hunger', f'Сильный голод {hungry} дн. из '
                                  f'{len(days)} по вашим отметкам.'))
    return reasons


def situations(user, today):
    """(topic, reason) pairs, most important first: the scales, then the
    diary, then the check-ins."""

    return (weight_reasons(user, today) + diary_reasons(user, today)
            + checkin_reasons(user, today))
