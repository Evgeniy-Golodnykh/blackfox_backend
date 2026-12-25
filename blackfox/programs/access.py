"""Which days of a program a client sees.

Calendar programs (one stream for everyone): day 1 is the program's
start date, day N falls on the N-th date from it, and a client sees the
days from the one they joined on. Personal programs: day 1 is the day the
client started. Either way a day opens on its date (in the client's time
zone); the first TRIAL_DAYS from joining are free, the rest need paid
access.

One-off programs («once», a plan of a fixed length bought once) run from
the client's own day 1 — the date they picked — and once bought stay open
to the end and after.

The staff can open access by dates: from an earlier date (the client then
sees the days that passed before they joined — a calendar stream) and, for a
subscription, up to a set date inclusive (`paid_until`; a bought one-off
program stays open for good).

A free program — its price set to 0 ₽ — is open to everyone in full: no
free week, no paywall, no payment reminders. Days still open on their
dates."""

from datetime import timedelta

TRIAL_DAYS = 7
PERIOD_DAYS = 30


def schedule_of(program):
    from programs.models import ProgramSchedule

    try:
        return program.schedule
    except ProgramSchedule.DoesNotExist:
        return None


def info_of(program):
    from programs.models import ProgramInfo

    try:
        return program.info
    except ProgramInfo.DoesNotExist:
        return None


def is_once(program):
    info = info_of(program)
    return bool(info and info.kind == info.Kind.ONCE)


def weeks_of(program):
    info = info_of(program)
    return info.weeks if info and is_once(program) else None


def is_calendar(program):
    if is_once(program):
        return False
    schedule = schedule_of(program)
    return bool(schedule and schedule.mode == schedule.Mode.CALENDAR
                and schedule.starts_on)


def origin(enrollment):
    """The date of day 1 for this client."""

    if is_calendar(enrollment.program):
        return enrollment.program.schedule.starts_on
    return enrollment.started_on


def day_date(enrollment, day):
    return origin(enrollment) + timedelta(days=day - 1)


def day_number(enrollment, date):
    return (date - origin(enrollment)).days + 1


def current_day(enrollment, today):
    return day_number(enrollment, today)


def trial_start(enrollment):
    """Joining before a calendar program starts: the free week begins with
    its first day."""

    return max(enrollment.started_on, origin(enrollment))


def trial_end(enrollment):
    return trial_start(enrollment) + timedelta(days=TRIAL_DAYS - 1)


def visible_from(enrollment):
    """The earliest date the client sees: the day they joined, or an
    earlier one the staff opened access from (not before day 1)."""

    start = trial_start(enrollment)
    if enrollment.access_from and enrollment.access_from < start:
        return max(enrollment.access_from, origin(enrollment))
    return start


def first_day(enrollment):
    """The earliest day the client sees (the one they joined on, or the
    one access was opened from)."""

    return day_number(enrollment, visible_from(enrollment))


def trial_left(enrollment, today):
    if today > trial_end(enrollment):
        return 0
    return (trial_end(enrollment) - max(today, trial_start(enrollment))
            ).days + 1


def ends_on(enrollment):
    """The last date of a one-off program (None for the others)."""

    weeks = weeks_of(enrollment.program)
    return day_date(enrollment, weeks * 7) if weeks else None


def personal_of(program):
    """The coach's program for one client (None for the shop's)."""

    from programs.models import PersonalProgram

    try:
        return program.personal
    except PersonalProgram.DoesNotExist:
        return None


def last_open_day(personal, enrollment, today):
    """The last day of a personal program the client sees: today's, or
    the whole calendar week's (to Sunday) — up to the pause."""

    until = today
    if personal.opens == personal.Opens.WEEK:
        until = today + timedelta(days=6 - today.weekday())
    if (personal.status == personal.Status.PAUSED and personal.paused_on
            and personal.paused_on <= until):
        until = personal.paused_on - timedelta(days=1)
    if personal.auto_close and personal.access_until:
        until = min(until, personal.access_until)
    if today < enrollment.started_on:
        return 0
    return day_number(enrollment, until)


def is_free(program):
    """Price 0 ₽: the whole program is free (no price — «Цена скоро»).
    A personal program: nothing to pay in the app."""

    from programs.models import ProgramPrice

    if program.is_group or personal_of(program) is not None:
        return True
    try:
        return program.price.rubles == 0
    except ProgramPrice.DoesNotExist:
        return False


def has_paid(enrollment, today):
    """Access beyond the free week: paid for, or the program is free."""

    if is_free(enrollment.program):
        return True
    if not enrollment.paid_until:
        return False
    if is_once(enrollment.program):
        return True  # bought once — open for good
    return today <= enrollment.paid_until


def full_access_until(enrollment, today):
    """`paid_until` when the admin opens access: a one-off program — to its
    end; a subscription — 30 more days (from today if it has run out)."""

    if is_once(enrollment.program):
        return ends_on(enrollment) or today
    base = enrollment.paid_until
    if not base or base < today:
        base = today - timedelta(days=1)
    return base + timedelta(days=PERIOD_DAYS)


def day_state(day, enrollment, today):
    """'open', 'later' (its date hasn't come), 'before' (before the client
    joined) or 'paywall'. A personal program: 'open', 'later', 'paused'
    (the coach stopped it) or 'closed' (the coach closed access)."""

    personal = personal_of(enrollment.program)
    if personal is not None:
        if personal.status == personal.Status.CLOSED:
            return 'closed'
        if personal.expired(today):
            return 'closed'
        if day < 1:
            return 'before'
        if day <= last_open_day(personal, enrollment, today):
            return 'open'
        return ('paused' if personal.status == personal.Status.PAUSED
                else 'later')

    if day > current_day(enrollment, today):
        return 'later'
    if day < first_day(enrollment):
        return 'before'
    if (day_date(enrollment, day) <= trial_end(enrollment)
            or has_paid(enrollment, today)):
        return 'open'
    return 'paywall'
