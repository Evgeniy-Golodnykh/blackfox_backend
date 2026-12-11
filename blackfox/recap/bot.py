"""«Итоги готовы»: the bot's note when a recap opens — the day after a
month, quarter or half-year ends, and the year's on 15 December. With
the recap's picture (share variant 23) and a button to its stories in
the app. When several open the same day (1 January: the month, the
quarter and the half-year), only the longest is announced. Sent once
per recap; a day or two late is fine (the server was down), later isn't.
"""

from datetime import date, timedelta

from recap.periods import KINDS, opened_on, period_of, phrase
from recap.stats import MIN_LOGGED, logged_days

KIND = 'recap'
LATE_DAYS = 2


def opening(today):
    """[(kind, start)] whose recap opened in the last LATE_DAYS days,
    longest first."""

    found = []
    for kind in reversed(KINDS):
        for back in range(LATE_DAYS + 1):
            day = today - timedelta(days=back)
            start = start_opened_on(kind, day)
            if start is not None and (kind, start) not in found:
                found.append((kind, start))
    return found


def start_opened_on(kind, day):
    """The start of the period of `kind` whose recap opens on `day`."""

    if kind == 'year':
        start = date(day.year, 1, 1)
    else:
        last = day - timedelta(days=1)
        months = {'month': 1, 'quarter': 3, 'half': 6}[kind]
        start = date(last.year, (last.month - 1) // months * months + 1, 1)
    if period_of(kind, start) and opened_on(kind, start) == day:
        return start
    return None


def ready_message(user, today, announced):
    """The note for the longest recap that just opened and has enough
    in the diary, or None. `announced`: details already logged."""

    from share.data import recap_data

    if user.role != user.Roles.USER:
        return None
    for kind, start in opening(today):
        detail = f'{kind}:{start.isoformat()}'
        _, end = period_of(kind, start)
        if detail in announced or len(logged_days(
                user, start, min(end, today))) < MIN_LOGGED[kind]:
            continue
        data = recap_data(user, kind, start, today)
        if data is None:
            continue
        return note(kind, start, data)
    return None


def note(kind, start, data):
    """The note itself, from the recap's numbers (share.data.recap_data)."""

    from tgbot.digest import Message

    data = {**data, 'variant': 23}
    head = f'🏁 Ваши итоги за {phrase(kind, start)} готовы'
    lines = [f'{data["logged"]} {data["loggedWord"]} в дневнике, '
             f'{data["normPct"]}% — в норме.']
    if data['streak'] > 1:
        lines.append(f'Лучшая серия — {data["streak"]} '
                     f'{data["streakWord"]} подряд.')
    if data['weight']:
        change = f'{abs(data["weight"]):.1f}'.replace('.', ',')
        lines.append(f'Вес: {"минус" if data["weight"] < 0 else "плюс"} '
                     f'{change} кг.')
    lines.append('Посмотрите историю и поделитесь картинкой.')
    text = head + '\n\n' + '\n'.join(lines)
    return Message(
        kind=KIND,
        text=text,
        caption=text,
        button=('Смотреть итоги', f'/recap/{kind}/{start.isoformat()}'),
        detail=f'{kind}:{start.isoformat()}',
        share=data,
    )
