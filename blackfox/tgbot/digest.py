"""What the bot says: the evening report, the Monday summary, reminders.

Plain text, no markup. The numbers follow the app (computeNormStreak in
src/features/stats/utils.ts), so the bot and the app never disagree.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional, Tuple

from activity.cycles import burned as energy_by_date
from checkins.models import DailyCheckin, WeighIn
from training.models import BodyStatsDiary, FoodDiary

MONTHS = ('января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля',
          'августа', 'сентября', 'октября', 'ноября', 'декабря')

NBSP = ' '


@dataclass
class Message:
    kind: str
    text: str
    button: Optional[Tuple[str, str]] = None  # (text, app path)
    # For the picture version: a one-line caption (seen in the chat list)
    # and the date the card is for.
    caption: Optional[str] = None
    card_date: Optional[date] = None
    # Ready inline buttons (e.g. «Принял всё» under a supplement reminder);
    # instead of `button` when given.
    markup: Optional[dict] = None
    # Other kinds this message stands for (the merged «Доброе утро»), each
    # logged as sent too.
    also: Tuple[str, ...] = ()
    # The text uses <b>; names in it are escaped.
    html: bool = False
    # Logged with the message: which fact it was.
    detail: str = ''
    # A «Поделиться» picture's data (share.data.build) to send as the
    # photo, captioned with `caption`.
    share: Optional[dict] = None


def num(value):
    """1840 → «1 840» (no-break space, like the app)."""

    return f'{round(value):,}'.replace(',', NBSP)


def kg(value):
    return f'{value:.1f}'.replace('.', ',')


def day_month(date):
    return f'{date.day} {MONTHS[date.month - 1]}'


def has_food(entry):
    return entry is not None and (entry.calories_actual or 0) > 0


def in_norm(entry):
    """Calories at most the target and protein at least the target; a
    missing (0) target doesn't count against the day."""

    calories_ok = (not entry.calories_target
                   or entry.calories_actual <= entry.calories_target)
    protein_ok = (not entry.protein_target
                  or (entry.protein_actual is not None
                      and entry.protein_actual >= entry.protein_target))
    return calories_ok and protein_ok


def diary_by_date(user, since, until):
    return {
        entry.date: entry
        for entry in FoodDiary.objects.filter(
            user=user, date__gte=since, date__lte=until,
        )
    }


def norm_streak(user, until):
    """Days in a row in the norm, ending on `until` (inclusive). A day with
    no food logged, or out of the norm, ends it."""

    diary = diary_by_date(user, until - timedelta(days=120), until)
    streak, day = 0, until
    while has_food(diary.get(day)) and in_norm(diary[day]):
        streak += 1
        day -= timedelta(days=1)
    return streak


def plural(n, one, few, many):
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def days_word(n):
    if n % 10 == 1 and n % 100 != 11:
        return 'день'
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return 'дня'
    return 'дней'


# ----- evening report ------------------------------------------------------

def burned_on(user, date):
    """Calories burned that day (from Apple Health via FatSecret), or None."""

    return energy_by_date(user, date=date).get(date)


def signed(value):
    """−495 / +120 — the balance of eaten minus burned."""

    return f'−{num(-value)}' if value < 0 else f'+{num(value)}'


def day_comment(user, date):
    from coaching.comments import comment_on

    comment = comment_on(user, date)
    return comment.text if comment else None


def with_comment(user, date, lines, caption):
    """Adds the coach's comment on the day to the report's lines; returns
    the caption, marked when there is one."""

    comment = day_comment(user, date)
    if not comment:
        return caption
    lines += ['', f'💬 Тренер: {comment}']
    return caption + ' · 💬 комментарий тренера'


def nutrient_lines(entry):
    for label, actual, goal in (
        ('Белки', entry.protein_actual, entry.protein_target),
        ('Жиры', entry.fat_actual, entry.fat_target),
        ('Углеводы', entry.carbohydrate_actual, entry.carbohydrate_target),
        ('Клетчатка', entry.fiber_actual, entry.fiber_target),
    ):
        if actual is None:
            continue
        yield (f'{label} {num(actual)} / {num(goal)} г' if goal
               else f'{label} {num(actual)} г')


def daily_report(user, date):
    """The day's numbers against the plan, or None if nothing was logged."""

    entry = FoodDiary.objects.filter(user=user, date=date).first()
    if not has_food(entry):
        return None

    lines = [f'📊 Отчёт за {day_month(date)}', '']
    calories = entry.calories_actual
    target = entry.calories_target
    caption = f'📊 {day_month(date)} · {num(calories)}'
    if target:
        percent = round(calories / target * 100)
        lines.append(f'{num(calories)} / {num(target)} ккал · {percent}%')
    else:
        lines.append(f'{num(calories)} ккал')
    lines.extend(nutrient_lines(entry))

    if target:
        lines.append('')
        diff = calories - target
        caption += f' / {num(target)} ккал · '
        if diff > target * 0.1:
            lines.append(f'⬆️ Больше нормы на {num(diff)} ккал')
            caption += f'⬆️ +{num(diff)}'
        elif diff < -target * 0.1:
            lines.append(f'⬇️ Меньше нормы на {num(-diff)} ккал')
            caption += f'⬇️ −{num(-diff)}'
        else:
            lines.append('✅ В пределах нормы')
            caption += '✅ в норме'
        protein_left = ((entry.protein_target or 0) - entry.protein_actual
                        if entry.protein_actual is not None else 0)
        if entry.protein_target and protein_left > entry.protein_target * 0.1:
            lines.append(f'🥩 Белка не хватило {num(protein_left)} г')
        streak = norm_streak(user, date)
        if streak >= 2:
            lines.append(f'🔥 {streak} {days_word(streak)} подряд в норме')
    else:
        caption += ' ккал'

    burned = burned_on(user, date)
    if burned:
        lines += ['', f'⚡️ Потрачено {num(burned)} ккал · баланс '
                      f'≈ {signed(calories - burned)} (оценка)']

    caption = with_comment(user, date, lines, caption)

    return Message(
        kind='daily_report',
        text='\n'.join(lines),
        button=('Открыть день', f'/stats?day={date.isoformat()}'),
        caption=caption,
        card_date=date,
    )


# ----- Monday summary ------------------------------------------------------

def weights_by_date(user, since, until):
    """FatSecret weigh-ins, filled in with check-in weights."""

    weights = {
        c.date: float(c.weight)
        for c in DailyCheckin.objects.filter(
            user=user, date__gte=since, date__lte=until, weight__isnull=False,
        )
    }
    for row in WeighIn.objects.filter(user=user, date__range=(since, until)):
        weights.setdefault(row.date, float(row.weight))
    for entry in FoodDiary.objects.filter(
        user=user, date__gte=since, date__lte=until, weight_actual__gt=0,
    ):
        weights[entry.date] = entry.weight_actual
    return weights


def average(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def weekly_report(user, monday):
    """The week before `monday` (Mon–Sun), or None if nothing was logged."""

    start, end = monday - timedelta(days=7), monday - timedelta(days=1)
    diary = diary_by_date(user, start, end)
    logged = [e for e in diary.values() if has_food(e)]
    if not logged:
        return None

    if start.month == end.month:
        period = f'{start.day}–{end.day} {MONTHS[end.month - 1]}'
    else:
        period = f'{day_month(start)} – {day_month(end)}'
    lines = [f'🏆 Итоги недели · {period}', '',
             f'Записей: {len(logged)} из 7 дней']

    avg_calories = average(e.calories_actual for e in logged)
    targets = [e.calories_target for e in logged if e.calories_target]
    if targets:
        lines.append(f'Средние калории: {num(avg_calories)} / '
                     f'{num(average(targets))}')
        on_target = sum(
            1 for e in logged if e.calories_target
            and abs(e.calories_actual - e.calories_target)
            <= e.calories_target * 0.1
        )
        lines.append(f'Дней в норме (±10%): {on_target}')
    else:
        lines.append(f'Средние калории: {num(avg_calories)}')

    weights = weights_by_date(user, start - timedelta(days=7), end)
    this_week = average(w for d, w in weights.items() if d >= start)
    last_week = average(w for d, w in weights.items() if d < start)
    if this_week is not None and last_week is not None:
        delta = round(this_week - last_week, 1)
        sign = '−' if delta < 0 else '+'
        lines.append(f'Вес: {kg(last_week)} → {kg(this_week)} кг '
                     f'({sign}{kg(abs(delta))})')
    elif this_week is not None:
        lines.append(f'Вес: {kg(this_week)} кг')

    from tgbot import cards  # cards builds on this module

    data = cards.week_card(user, monday)
    win = cards.week_win(data) if data else None
    if win:
        lines[1:1] = [f'Победа недели: {win[1]}', '']
    caption = cards.week_caption(data, period) if data else lines[0]
    # «Поделиться» opens the week's picture for stories in the app.
    share = f'/more/share?variant=4&date={start.isoformat()}'
    markup = {'inline_keyboard': [
        [app_button('📤 Поделиться в сторис', share)],
        [app_button('Открыть статистику', '/stats')],
    ]}
    return Message(kind='weekly_report', text='\n'.join(lines),
                   button=('Открыть статистику', '/stats'),
                   caption=caption, card_date=monday, markup=markup)


def app_button(text, path):
    from tgbot.telegram_api import web_app_button

    return web_app_button(text, path)['inline_keyboard'][0][0]


# ----- reminders -----------------------------------------------------------

def checkin_reminder(user, date):
    if DailyCheckin.objects.filter(user=user, date=date).exists():
        return None
    return Message(
        kind='checkin',
        text='Доброе утро! Чек-ин за 10 секунд: сон, бодрость, стресс, '
             'голод.',
        button=('Отметить', '/quick-add?section=checkin'),
    )


# How often a nudge may repeat while the person hasn't acted on it — a
# reminder sent every evening reads as nagging and gets the bot muted.
# Weigh-ins are the main signal: at least every other day, so the nudge
# comes back each evening until there is one; measurements rest a week.
REPEAT_AFTER_DAYS = {'measurements': 7}
MEASUREMENTS_EVERY_DAYS = 21
WEIGH_IN_EVERY_DAYS = 2


def evening_reminder(user, date, last_sent=None):
    """At most one, most useful first: food > streak > weigh-in > how to
    close the day > measurements. last_sent: {kind: date it was last
    sent}, so a weigh-in or measurements nudge doesn't come back every
    evening."""

    last_sent = last_sent or {}

    def rested(kind):
        sent = last_sent.get(kind)
        return sent is None or (date - sent).days >= REPEAT_AFTER_DAYS[kind]

    today = FoodDiary.objects.filter(user=user, date=date).first()
    if not has_food(today):
        return Message(
            kind='food',
            text='Еда за сегодня ещё не внесена — добавьте её в FatSecret, '
                 'и вечером пришлю отчёт.',
        )

    streak = norm_streak(user, date - timedelta(days=1))
    if streak >= 3 and not in_norm(today):
        protein_left = ((today.protein_target or 0) - today.protein_actual
                        if today.protein_actual is not None else None)
        over = today.calories_actual - (today.calories_target or 0)
        if today.calories_target and over > 0:
            hint = f'уже +{num(over)} ккал — на ужин что-то лёгкое'
        elif protein_left is None:
            hint = 'уточните количество белка в дневнике'
        elif protein_left > 0:
            hint = f'осталось добрать {num(protein_left)} г белка'
        else:
            hint = 'чуть-чуть до нормы'
        return Message(
            kind='streak',
            text=f'Серия {streak} {days_word(streak)} в норме — не '
                 f'прерывайте: {hint}.',
            button=('Открыть день', f'/stats?day={date.isoformat()}'),
        )

    since = date - timedelta(days=WEIGH_IN_EVERY_DAYS - 1)
    if not weights_by_date(user, since, date):
        return Message(
            kind='weigh_in',
            text='Два дня без взвешивания. Завтра утром взвесьтесь натощак '
                 'и внесите вес — так тренер видит настоящую динамику.',
            button=('Внести вес', '/quick-add?section=checkin'),
        )

    close = close_day(user, date)
    if close:
        return close

    last = BodyStatsDiary.objects.filter(user=user).order_by('-date').first()
    due = last is None or (date - last.date).days >= MEASUREMENTS_EVERY_DAYS
    if due and rested('measurements'):
        return Message(
            kind='measurements',
            text='Пора обновить замеры: талия, живот, бёдра — раз в три '
                 'недели видно, как меняется фигура.',
            button=('Внести замеры', '/quick-add?section=measure'),
        )
    return None


REMINDER_KINDS = ('food', 'streak', 'close_day', 'weigh_in', 'measurements')


def close_day(user, date):
    """«Как закрыть день»: the evening's numbers and one plain food that
    closes what is short — the app's «Подсказка к еде», by the same rules.
    None when there is nothing worth saying."""

    from aicoach.food_hint import hint_for, num as fmt

    found = hint_for(user, date)
    hint = found and found['hint']
    if not hint or hint['kind'] == 'over' or not found['options']:
        return None
    diary = FoodDiary.objects.get(user=user, date=date)
    lines = ['Вечер 🌙 По дневнику:',
             f'• калории {fmt(diary.calories_actual)} из '
             f'{fmt(diary.calories_target or 0)}']
    if diary.protein_target:
        left = diary.protein_target - (diary.protein_actual or 0)
        tail = f' — до нормы {fmt(left)} г' if left >= 1 else ''
        lines.append(f'• белок {fmt(diary.protein_actual or 0)} из '
                     f'{fmt(diary.protein_target)} г{tail}')
    if diary.sugar_target:
        lines.append(f'• сладкое {fmt(diary.sugar_actual or 0)} из '
                     f'{fmt(diary.sugar_target)} г')
    first = found['options'][0]
    lines += ['', f'На вечер: {first["name"].lower()} — {first["gain"]}.']
    return Message(kind='close_day', text='\n'.join(lines),
                   button=('Чем закрыть день', '/stats'))


def week_plan(user, date):
    """Sunday: plan the week's meals and the shopping — fewer decisions,
    fewer slips."""

    return Message(
        kind='week_plan',
        text='Воскресенье — день плана 🗓 Набросайте меню на неделю и список '
             'покупок: с готовым планом меньше решений и срывов, а '
             'повторять удачные дни — нормально.',
    )


def gain_meal(user, date):
    """Gaining, and by 18:00 under half the day's calories: one more
    meal."""

    from training.goals import GAIN, goal_of
    from training.models import Project

    if goal_of(Project.objects.filter(user=user).first()) != GAIN:
        return None
    today = FoodDiary.objects.filter(user=user, date=date).first()
    if not today or not today.calories_target:
        return None
    if today.calories_actual >= today.calories_target * 0.5:
        return None
    left = today.calories_target - today.calories_actual
    return Message(
        kind='gain_meal',
        text=f'К вечеру съедено {num(today.calories_actual)} из '
             f'{num(today.calories_target)} ккал. На наборе важно '
             f'добирать: ещё один приём — до нормы {num(left)} ккал. '
             f'Молоко с бананом или овсянка — плюс 350 ккал без тяжести.',
        button=('Открыть день', f'/stats?day={date.isoformat()}'),
    )
