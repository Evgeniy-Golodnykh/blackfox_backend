"""The «Анализы» card on the client's «Сегодня» — one at a time.

A coach's ask always shows until done or closed. Our own reminders — the
«Знание дня» a week after the start, «Пора пересдать» half a year after
the last form, Фокс's word when check-ins say «мало сил» or the deficit
has gone on long — come no more often than once in two weeks, and stop
after two closed in a row. Фокс's word here is a rule, not the AI: lab
results never go to it."""

from datetime import timedelta

from django.db.models import F
from django.utils import timezone

from .models import LabNudge, LabReport
from .status import status

PAUSE_DAYS = 14
RETEST_DAYS = 182
INTRO_AFTER_DAYS = 7
FOX_EVERY_DAYS = 90
OWN = ('intro', 'retest', 'fox')


def name_of(user):
    full = ' '.join(p for p in (user.first_name, user.last_name) if p)
    return full or user.username


def card(nudge, items=None):
    kind = nudge.kind
    if kind == 'coach':
        who = name_of(nudge.coach) if nudge.coach else 'Тренер'
        return {'id': nudge.id, 'kind': kind, 'tag': 'Тренер',
                'title': f'{who} просит загрузить анализы',
                'text': nudge.note or 'Загрузите последний анализ крови — '
                                      'так тренер точнее соберёт питание.',
                'button': 'Загрузить', 'items': []}
    if kind == 'retest':
        months = 6
        return {'id': nudge.id, 'kind': kind, 'tag': 'Пора пересдать',
                'title': f'С прошлого анализа прошло {months} месяцев',
                'text': 'Что проверить в первую очередь:' if items else
                        'Сдайте анализы ещё раз — увидите, что изменилось.',
                'button': 'Загрузить новый', 'items': items or []}
    if kind == 'fox':
        return {'id': nudge.id, 'kind': kind, 'tag': 'Фокс подсказывает',
                'title': 'Стоит проверить анализы',
                'text': nudge.note, 'button': 'Загрузить анализ',
                'items': []}
    return {'id': nudge.id, 'kind': kind, 'tag': 'Знание дня',
            'title': 'Анализы покажут то, чего не видно в дневнике',
            'text': 'Ферритин, витамин D, B12 и липиды влияют на энергию и '
                    'восстановление. Загрузите бланк — разберём его.',
            'button': 'Загрузить анализ', 'items': []}


def retest_items(report):
    items = []
    for result in report.results.all():
        state = status(result.value, result.ref_low, result.ref_high,
                       result.sign)
        if state in ('out', 'edge'):
            items.append({'name': result.name, 'status': state})
    items.sort(key=lambda i: i['status'] != 'out')
    return items[:4]


def low_energy(user, today):
    from checkins.models import DailyCheckin

    return DailyCheckin.objects.filter(
        user=user, date__gte=today - timedelta(days=14),
        wellbeing__lte=2).count() >= 3


def long_deficit(user, today):
    from training.models import FoodDiary

    rows = FoodDiary.objects.filter(
        user=user, date__gte=today - timedelta(days=56),
        calories_actual__gt=0, calories_target__gt=0)
    if rows.count() < 30:
        return False
    under = rows.filter(calories_actual__lt=F('calories_target') * 0.85)
    return under.count() >= rows.count() * 0.7


def fox_reason(user, today):
    if low_energy(user, today):
        return ('В чек-инах за две недели часто «мало сил». Иногда причина '
                'в железе, витамине D или щитовидке — анализ это покажет.')
    if long_deficit(user, today):
        return ('Вы уже два месяца в заметном дефиците калорий. Хороший '
                'момент проверить ферритин, гормоны и щитовидку.')
    return ''


def own_choice(user, today, reports):
    """A new reminder of ours to show, or None."""

    nudges = LabNudge.objects.filter(user=user, kind__in=OWN)
    if reports:
        latest = reports[0]
        due = latest.taken <= today - timedelta(days=RETEST_DAYS)
        if due and not nudges.filter(kind='retest',
                                     created_at__gte=latest.created_at
                                     ).exists():
            return LabNudge(user=user, kind='retest')
        return None
    joined = timezone.localdate(user.date_joined)
    if not nudges.filter(kind='intro').exists():
        if joined <= today - timedelta(days=INTRO_AFTER_DAYS):
            return LabNudge(user=user, kind='intro')
        return None
    recent_fox = nudges.filter(
        kind='fox', created_at__gte=timezone.now() - timedelta(
            days=FOX_EVERY_DAYS)).exists()
    if not recent_fox:
        reason = fox_reason(user, today)
        if reason:
            return LabNudge(user=user, kind='fox', note=reason)
    return None


def current(user):
    """The card to show now, or None."""

    if user.role != user.Roles.USER:
        return None
    today = timezone.localdate()
    coach = LabNudge.objects.filter(
        user=user, kind='coach', dismissed_at__isnull=True,
        done_at__isnull=True).select_related('coach').first()
    if coach is not None:
        return card(coach)
    reports = list(LabReport.objects.filter(user=user))
    own = LabNudge.objects.filter(user=user, kind__in=OWN)
    shown = own.filter(dismissed_at__isnull=True,
                       done_at__isnull=True).first()
    if shown is None:
        # Two of ours closed in a row (since the last form) — we stop.
        recent = own.order_by('-created_at')
        if reports:
            recent = recent.filter(created_at__gte=reports[0].created_at)
        last_two = list(recent[:2])
        if len(last_two) == 2 and all(n.dismissed_at for n in last_two):
            return None
        last = (own.filter(dismissed_at__isnull=False)
                .order_by('-dismissed_at').first())
        if last and last.dismissed_at >= timezone.now() - timedelta(
                days=PAUSE_DAYS):
            return None
        shown = own_choice(user, today, reports)
        if shown is None:
            return None
        shown.save()
    items = retest_items(reports[0]) if (
        shown.kind == 'retest' and reports) else None
    return card(shown, items)


def dismiss(user, pk):
    return LabNudge.objects.filter(user=user, pk=pk,
                                   dismissed_at__isnull=True).update(
        dismissed_at=timezone.now()) > 0


def ask(coach, client, note):
    """The coach's ask: one open card for the client, and a word in the
    bot. Returns the nudge."""

    from programs.personal import send_in_background

    note = (note or '').strip()[:300]
    nudge = LabNudge.objects.filter(
        user=client, kind='coach', dismissed_at__isnull=True,
        done_at__isnull=True).first()
    if nudge is None:
        nudge = LabNudge.objects.create(user=client, kind='coach',
                                        coach=coach, note=note)
    else:
        nudge.coach, nudge.note = coach, note
        nudge.save(update_fields=('coach', 'note'))
    text = f'🧪 {name_of(coach)} просит загрузить анализы.'
    if note:
        text += f'\n{note}'
    send_in_background(client, text, ('Загрузить', '/more/labs/upload'))
    return nudge
