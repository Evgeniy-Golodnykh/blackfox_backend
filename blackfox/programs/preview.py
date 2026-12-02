"""The program as staff see it, and what a client sees before starting.

Staff (the admin, the program's coaches): every day open — to check how a
workout came out and fix it, whatever the dates, the free week or the
subscription. Before starting, a client sees the titles of the next days.
"""

from datetime import timedelta

from programs.access import TRIAL_DAYS, is_calendar, is_once, weeks_of
from programs.models import ProgramEnrollment, WorkoutLog

TEASER_DAYS = 14


def day_one(program, today):
    """A calendar program's start date; the others — as if started today."""

    if is_calendar(program):
        return program.schedule.starts_on
    return today


def staff_overview(program, user, today):
    """The same shape as views.overview, every day open (preview: True)."""

    starts = day_one(program, today)
    days = list(program.days.all())
    enrollment = ProgramEnrollment.objects.filter(user=user,
                                                  program=program).first()
    logs = {log.day_id: log for log in WorkoutLog.objects.filter(
        user=user, day__program=program)} if enrollment else {}
    now = (today - starts).days + 1
    today_row = next((d for d in days if d.day == now), None)
    upcoming = next((d for d in days if d.day > now), None)
    weeks = weeks_of(program)

    def when(day):
        return starts + timedelta(days=day - 1)

    return {
        'program': program.slug,
        'title': program.title,
        'mode': 'calendar' if is_calendar(program) else 'personal',
        'kind': 'once' if is_once(program) else 'subscription',
        'weeks': weeks,
        'ends_on': when(weeks * 7) if weeks else None,
        'can_reschedule': False,
        'starts_on': starts,
        'started_on': starts,
        'current_day': now,
        'trial_days': TRIAL_DAYS,
        'trial_ends_on': starts,
        'trial_left': 0,
        'paid': True,
        'paid_until': None,
        'total_days': days[-1].day if days else 0,
        'today': (None if today_row is None else {
            'day': today_row.day, 'title': today_row.title, 'state': 'open',
            'done': today_row.pk in logs}),
        'next_day': upcoming.day if upcoming else None,
        'next_date': when(upcoming.day) if upcoming else None,
        'days': [{
            'day': d.day,
            'date': when(d.day),
            'title': d.title,
            'state': 'open',
            'done': d.pk in logs,
            'level': logs[d.pk].level if d.pk in logs else None,
        } for d in days],
        'done_count': len([d for d in days if d.pk in logs]),
        # The staff view: no free week, no paywall; marking a workout done
        # needs the program started.
        'preview': True,
        'enrolled': enrollment is not None,
    }


def teaser(program, today):
    """The next two weeks' titles for a client who hasn't started: [{day,
    date, title}] — dates as if started today (a calendar program: its
    dates)."""

    starts = day_one(program, today)
    now = max((today - starts).days + 1, 1)
    rows = program.days.filter(day__gte=now,
                               day__lt=now + TEASER_DAYS).order_by('day')
    return [{'day': d.day, 'date': starts + timedelta(days=d.day - 1),
             'title': d.title} for d in rows]
