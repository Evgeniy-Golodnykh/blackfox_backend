"""The bot's reminders about a program's access running out, so nobody
finds out only by running into a closed workout:

    trial_ends   the day before the free week's last day
    paid_ends_3  3 days of a paid subscription left (today included)
    paid_ends_1  the subscription's last day
    access_over  the day after access ended — the workouts are on pause

A one-off program bought once stays open, so it only hears about the end
of its free week. One reminder a day at most (the soonest program first);
each goes out once — NotificationLog in tgbot.scheduler.

Online payment isn't there yet: the button opens the program, whose
«Оформить подписку» says how to pay for now.
"""

from datetime import timedelta

from django.db.models import Max

from programs.access import (
    current_day, has_paid, info_of, is_free, is_once, trial_end, trial_left,
)
from programs.models import ProgramDay, ProgramEnrollment, ProgramPrice

KINDS = ('trial_ends', 'paid_ends_3', 'paid_ends_1', 'access_over')
MONTHS = ('января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля',
          'августа', 'сентября', 'октября', 'ноября', 'декабря')


def day_month(day):
    return f'{day.day} {MONTHS[day.month - 1]}'


def price_line(program, once):
    rubles = (ProgramPrice.objects.filter(program=program)
              .values_list('rubles', flat=True).first())
    if not rubles:
        return ''
    amount = f'{rubles:,}'.replace(',', ' ')
    return (f'Программа целиком — {amount} ₽.' if once
            else f'Подписка — {amount} ₽ за 30 дней.')


def path_of(program):
    info = info_of(program)
    sport = info.sport if info else program.slug
    return f'/more/online-programs/{sport}/{program.slug}'


def is_over(enrollment, today):
    """The program has no workouts left from today on."""

    last = ProgramDay.objects.filter(program=enrollment.program).aggregate(
        last=Max('day'))['last']
    return last is None or current_day(enrollment, today) > last


def reminder_kind(enrollment, today):
    """Which reminder is due for this program today, or None."""

    if current_day(enrollment, today) < 1 or is_over(enrollment, today):
        return None
    if is_free(enrollment.program):
        return None  # nothing to pay for
    once = is_once(enrollment.program)
    paid = has_paid(enrollment, today)
    if not paid and trial_left(enrollment, today) == 2:
        return 'trial_ends'
    if paid and not once:
        left = (enrollment.paid_until - today).days + 1
        if left == 3:
            return 'paid_ends_3'
        if left == 1:
            return 'paid_ends_1'
    if not paid:
        ended = max(trial_end(enrollment),
                    enrollment.paid_until or trial_end(enrollment))
        if ended == today - timedelta(days=1):
            return 'access_over'
    return None


def reminder_text(kind, enrollment):
    program = enrollment.program
    once = is_once(program)
    title = program.title
    price = price_line(program, once)
    if kind == 'trial_ends':
        text = (f'⏳ {title}: завтра последний бесплатный день.\n\n'
                + ('Чтобы пройти программу до конца — купите её. '
                   if once else
                   'Чтобы тренировки шли дальше без перерыва — оформите '
                   'подписку. '))
    elif kind == 'paid_ends_3':
        text = (f'⏳ {title}: доступ до '
                f'{day_month(enrollment.paid_until)} — осталось 3 дня.\n\n'
                'Продлите заранее, чтобы не было перерыва. ')
    elif kind == 'paid_ends_1':
        text = (f'⏳ {title}: сегодня последний день доступа.\n\n'
                'Продлите подписку, чтобы завтрашняя тренировка открылась. ')
    else:
        text = (f'⏸ {title}: тренировки на паузе — доступ закончился.\n\n'
                'Дневник и результаты сохранены. Продлите — и продолжите '
                'с текущего дня. ')
    return (text + price).strip()


BUTTONS = {
    'trial_ends': 'Оформить подписку',
    'paid_ends_3': 'Продлить',
    'paid_ends_1': 'Продлить',
    'access_over': 'Продолжить',
}


def access_message(user, today):
    """The access reminder due for this user today, or None."""

    from tgbot.digest import Message

    enrollments = (ProgramEnrollment.objects
                   .select_related('program', 'program__schedule')
                   .filter(user=user, program__is_published=True,
                           left_on__isnull=True)
                   .order_by('started_on'))
    for enrollment in enrollments:
        kind = reminder_kind(enrollment, today)
        if kind is None:
            continue
        once = is_once(enrollment.program)
        button = ('Купить программу' if once and kind == 'trial_ends'
                  else BUTTONS[kind])
        return Message(kind=kind, text=reminder_text(kind, enrollment),
                       button=(button, path_of(enrollment.program)))
    return None
