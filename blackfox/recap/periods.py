"""The periods a recap («Итоги») is for: a month, a quarter, a half-year
or a year — calendar ones, each once it is over. The year also opens a
little before it ends, on 15 December, for «Итоги года» before the
holidays."""

from datetime import date, timedelta

KINDS = ('month', 'quarter', 'half', 'year')
YEAR_OPENS = (12, 15)  # (month, day) of the year's own recap

MONTHS = ('январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль',
          'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь')


def months_long(kind):
    return {'month': 1, 'quarter': 3, 'half': 6, 'year': 12}[kind]


def add_months(day, n):
    month = day.month - 1 + n
    return date(day.year + month // 12, month % 12 + 1, 1)


def period_of(kind, start):
    """(start, end) of the period that begins on `start`, or None if
    `start` doesn't begin one of this kind."""

    if kind not in KINDS or start.day != 1:
        return None
    if (start.month - 1) % months_long(kind):
        return None
    end = add_months(start, months_long(kind)) - timedelta(days=1)
    return start, end


def title(kind, start):
    if kind == 'month':
        return f'{MONTHS[start.month - 1].capitalize()} {start.year}'
    if kind == 'quarter':
        return f'{(start.month - 1) // 3 + 1} квартал {start.year}'
    if kind == 'half':
        return f'{(start.month - 1) // 6 + 1} полугодие {start.year}'
    return str(start.year)


def is_open(kind, start, today):
    """Over, or the year from 15 December."""

    _, end = period_of(kind, start)
    if end < today:
        return True
    return kind == 'year' and today >= date(start.year, *YEAR_OPENS)


def latest(today):
    """The newest open period of each kind: [(kind, start)], shortest
    first."""

    found = []
    for kind in KINDS:
        n = months_long(kind)
        start = date(today.year, (today.month - 1) // n * n + 1, 1)
        if not is_open(kind, start, today):
            start = add_months(start, -n)
        found.append((kind, start))
    return found


def opened_on(kind, start):
    """The day the period's recap opens: the day after it ends, the year
    on 15 December."""

    if kind == 'year':
        return date(start.year, *YEAR_OPENS)
    _, end = period_of(kind, start)
    return end + timedelta(days=1)


def phrase(kind, start):
    """«ноябрь», «4 квартал», «2 полугодие», «2026 год» — after «за»."""

    if kind == 'month':
        return MONTHS[start.month - 1]
    if kind == 'year':
        return f'{start.year} год'
    return title(kind, start).rsplit(' ', 1)[0]
