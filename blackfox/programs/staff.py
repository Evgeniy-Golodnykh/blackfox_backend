"""Who manages a program and what they see: the admin — every program;
a coach the admin added to a program («тренер программы») — that one.
Its numbers (participants by status, active this week, how far the
workouts are written) and its participants."""

from datetime import timedelta

from django.db.models import Max

from programs.access import (
    has_paid, is_calendar, is_free, is_once, trial_end, visible_from,
)
from programs.models import (
    CoachDuties, ProgramAuthor, ProgramReview, TrainingProgram, WorkoutLog,
)

ACTIVE_DAYS = 7
RUNWAY_DAYS = 7


def clients_of(program):
    """The program's participants without its staff: the admins and the
    program's own coaches see every day anyway — they aren't clients."""

    rows = program.enrollments
    if program.is_group:
        rows = rows.filter(left_on__isnull=True)
    return (rows
            .exclude(user__role='admin')
            .exclude(user__authored_programs__program=program))


def can_manage(user, program):
    if not user.is_authenticated or not user.is_active:
        return False
    if user.is_admin:
        return True
    return user.is_coach and ProgramAuthor.objects.filter(
        program=program, user=user).exists()


def managed_programs(user):
    programs = TrainingProgram.objects.select_related(
        'schedule', 'info').prefetch_related('days')
    if user.is_admin:
        return programs.filter(personal__isnull=True)
    # Personal programs have their own list (programs/personal.py).
    return programs.filter(authors__user=user,
                           personal__isnull=True).distinct()


def duties_of(user):
    """{"nutrition", "programs"} — what the app's menu is built around."""

    if user.is_admin:
        return {'nutrition': True, 'programs': True}
    if not user.is_coach:
        return None
    row = CoachDuties.objects.filter(user=user).first()
    authored = ProgramAuthor.objects.filter(
        user=user, program__personal__isnull=True).exists()
    return {'nutrition': row.nutrition if row else True,
            'programs': bool(row and row.programs) or authored}


def person(user):
    full = ' '.join(p for p in (user.first_name, user.last_name) if p)
    return {'id': user.pk, 'username': user.username,
            'name': full or user.username}


def status_of(enrollment, today):
    """free — the program is free (0 ₽); trial — the free week is on; paid —
    access paid (bought); expired —
    the paid time ran out; ended — the free week is over, never paid."""

    if is_free(enrollment.program):
        return 'free'
    if has_paid(enrollment, today):
        return 'paid'
    if today <= trial_end(enrollment):
        return 'trial'
    return 'expired' if enrollment.paid_until else 'ended'


def last_done(program):
    """{user_id: the last date they logged a workout}."""

    return dict(WorkoutLog.objects.filter(day__program=program).values(
        'user_id').annotate(last=Max('done_on')).values_list('user_id',
                                                             'last'))


def program_stats(program, today):
    enrollments = list(clients_of(program).select_related(
        'program', 'program__schedule', 'program__info'))
    last = last_done(program)
    counts = {'total': len(enrollments), 'free': 0, 'trial': 0, 'paid': 0,
              'expired': 0, 'ended': 0}
    trial_ending = 0
    for e in enrollments:
        status = status_of(e, today)
        counts[status] += 1
        if status == 'trial' and trial_end(e) <= today + timedelta(days=2):
            trial_ending += 1
    since = today - timedelta(days=ACTIVE_DAYS)
    counts['active'] = sum(1 for e in enrollments
                           if last.get(e.user_id) and last[e.user_id] >= since)

    alerts = []
    scheduled_until = None
    if is_calendar(program) and program.schedule.starts_on:
        days = list(program.days.all())
        if days:
            scheduled_until = (program.schedule.starts_on
                               + timedelta(days=days[-1].day - 1))
        short = (scheduled_until is None
                 or scheduled_until < today + timedelta(days=RUNWAY_DAYS))
        if program.is_published and short:
            alerts.append({'kind': 'runway', 'until': scheduled_until})
    if trial_ending:
        alerts.append({'kind': 'trial_ending', 'count': trial_ending})
    expired_recently = sum(
        1 for e in enrollments if status_of(e, today) == 'expired'
        and e.paid_until >= today - timedelta(days=ACTIVE_DAYS))
    if expired_recently:
        alerts.append({'kind': 'expired', 'count': expired_recently})
    if not program.days.exists():
        alerts.append({'kind': 'empty'})
    review = ProgramReview.objects.filter(program=program).first()
    if review is not None and review.status in ('review', 'returned'):
        alerts.append({'kind': review.status, 'comment': review.comment})
    return {**counts, 'scheduled_until': scheduled_until, 'alerts': alerts}


def participants(programs, today):
    rows = []
    for program in programs:
        last = last_done(program)
        done = {}
        for user_id in WorkoutLog.objects.filter(
                day__program=program).values_list('user_id', flat=True):
            done[user_id] = done.get(user_id, 0) + 1
        for e in clients_of(program).select_related(
                'user', 'program', 'program__schedule', 'program__info'):
            info = getattr(program, 'info', None)
            rows.append({
                'id': e.pk,
                'program': program.slug,
                'program_title': program.title,
                'sport': info.sport if info else program.slug,
                **{k: v for k, v in person(e.user).items() if k != 'id'},
                'email': e.user.email,
                'started_on': e.started_on,
                'paid_until': e.paid_until,
                'access_from': e.access_from,
                'visible_from': visible_from(e),
                # A bought one-off program stays open: no «доступ до».
                'once': is_once(program),
                'status': status_of(e, today),
                'done': done.get(e.user_id, 0),
                'last_done_on': last.get(e.user_id),
            })
    rows.sort(key=lambda r: (r['last_done_on'] is None,
                             str(r['last_done_on'] or '')), reverse=False)
    return rows
