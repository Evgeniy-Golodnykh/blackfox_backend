"""Monday summary for a coach: whom to write to first, whom to keep an eye
on, whom to praise — over the week that just ended (Mon–Sun).

The rules follow «Нужно внимание» in the app (coaching/attention.py),
counted over the whole week instead of the last days. Each client is
listed once, in the most pressing group. Nothing here messages a client.
"""

from datetime import timedelta
from html import escape

from tgbot.digest import (MONTHS, Message, app_button, average, day_month,
                          diary_by_date, has_food, plural)

GROUP_LIMIT = 5
NO_FOOD_DAYS = 3        # days of the week without food → write
OFF_DAYS = 3            # days far from the target → write
OVER_SHARE = 1.10       # more than 10 % above the calories target
UNDER_SHARE = 0.70      # less than 70 % of it
LOW_SLEEP = 2.0         # average of the week's check-ins, 1–5
HIGH_SCORE = 4.0        # stress or hunger
WAITING_DAYS = 1        # joined, no plan yet
STRONG_WINS = ('weight', 'norm', 'workouts', 'protein', 'logged')


def name_of(user):
    full = ' '.join(p for p in (user.first_name, user.last_name) if p)
    return full or user.username


def score(value):
    return f'{value:.1f}'.replace('.', ',').replace(',0', '')


def days(n):
    return f'{n} {plural(n, "день", "дня", "дней")}'


def period_of(start, end):
    if start.month == end.month:
        return f'{start.day}–{end.day} {MONTHS[end.month - 1]}'
    return f'{day_month(start)} – {day_month(end)}'


def food_reasons(user, project, start, end):
    """No food logged, or calories far from the target, on 3+ days."""

    if project is None or not (user.fatsecret_token
                               and user.fatsecret_secret):
        return []
    first = max(start, project.start_date)
    if first > end:
        return []
    diary = diary_by_date(user, first, end)
    counted = (end - first).days + 1
    reasons = []
    empty = sum(1 for i in range(counted)
                if not has_food(diary.get(first + timedelta(days=i))))
    if empty >= NO_FOOD_DAYS:
        reasons.append(f'нет записей еды {empty} из {days(counted)}')
    targeted = [e for e in diary.values()
                if has_food(e) and e.calories_target]
    over = [e for e in targeted
            if e.calories_actual > e.calories_target * OVER_SHARE]
    under = [e for e in targeted
             if e.calories_actual < e.calories_target * UNDER_SHARE]
    if len(over) >= OFF_DAYS:
        extra = average(e.calories_actual / e.calories_target - 1
                        for e in over)
        reasons.append(f'калории выше нормы {days(len(over))}, '
                       f'в среднем +{round(extra * 100)}%')
    if len(under) >= OFF_DAYS:
        reasons.append(f'калории сильно ниже нормы {days(len(under))}')
    return reasons


def checkin_reasons(user, start, end):
    from checkins.models import DailyCheckin

    rows = list(DailyCheckin.objects.filter(
        user=user, date__gte=start, date__lte=end))
    if len(rows) < 2:
        return []
    parts = []
    sleep = average(c.sleep for c in rows)
    if sleep <= LOW_SLEEP:
        parts.append(f'сон {score(sleep)}')
    stress = average(c.stress for c in rows)
    if stress >= HIGH_SCORE:
        parts.append(f'стресс {score(stress)}')
    hunger = average(c.hunger for c in rows)
    if hunger >= HIGH_SCORE:
        parts.append(f'голод {score(hunger)}')
    return [' и '.join(parts) + ' в чек-инах'] if parts else []


def waiting_reasons(project, joined_at, end):
    if project is not None or joined_at is None:
        return []
    waited = (end - joined_at.date()).days + 1
    if waited > WAITING_DAYS:
        return [f'ждёт плана {days(waited)}']
    return []


def watch_reasons(user, project, end):
    from coaching.attention import weight_reasons

    return [r['text'][:1].lower() + r['text'][1:]
            for r in weight_reasons(user, project, end)]


def praise(user, monday):
    """The week's victory in a few words, or None."""

    from tgbot import cards

    data = cards.week_card(user, monday)
    if not data:
        return None
    win = cards.week_win(data)
    if not win or win[0] not in STRONG_WINS:
        return None
    in_norm = cards.week_in_norm(data)
    if win[0] == 'norm' and (in_norm or 0) < 5:
        return None
    text = win[1]
    if win[0] != 'norm' and in_norm is not None and in_norm >= 5:
        text += f', {in_norm} из 7 дней в норме'
    return text


def full_week(user, start, end):
    diary = diary_by_date(user, start, end)
    return all(has_food(diary.get(start + timedelta(days=i)))
               for i in range(7))


def groups_for(coach, monday):
    """(clients, full-week count, urgent, watch, good) — each group a list
    of (name, text)."""

    from django.contrib.auth import get_user_model

    from coaching.access import coached_ids
    from coaching.models import CoachClient
    from training.models import Project

    users = get_user_model()
    start, end = monday - timedelta(days=7), monday - timedelta(days=1)
    ids = coached_ids(coach)
    clients = list(users.objects.filter(
        pk__in=ids, is_active=True, role=users.Roles.USER,
    ).order_by('first_name', 'last_name', 'username'))
    projects = {p.user_id: p for p in Project.objects.filter(user_id__in=ids)}
    joined = dict(CoachClient.objects.filter(client_id__in=ids)
                  .values_list('client_id', 'joined_at'))
    urgent, watch, good = [], [], []
    full = 0
    for user in clients:
        project = projects.get(user.pk)
        if project is not None and full_week(user, start, end):
            full += 1
        reasons = (waiting_reasons(project, joined.get(user.pk), end)
                   + food_reasons(user, project, start, end)
                   + checkin_reasons(user, start, end))
        if reasons:
            urgent.append((name_of(user), '; '.join(reasons[:2])))
            continue
        reasons = watch_reasons(user, project, end)
        if reasons:
            watch.append((name_of(user), reasons[0]))
            continue
        text = praise(user, monday) if project is not None else None
        if text:
            good.append((name_of(user), text))
    return clients, full, urgent, watch, good


def section(title, rows):
    lines = ['', f'<b>{title}</b>']
    lines += [f'• <b>{escape(name)}</b> — {escape(text)}'
              for name, text in rows[:GROUP_LIMIT]]
    if len(rows) > GROUP_LIMIT:
        lines.append(f'…и ещё {len(rows) - GROUP_LIMIT}')
    return lines


def coach_summary(coach, monday):
    """The Monday message for this coach, or None without clients."""

    clients, full, urgent, watch, good = groups_for(coach, monday)
    if not clients:
        return None
    start, end = monday - timedelta(days=7), monday - timedelta(days=1)
    total = len(clients)
    head = f'{total} {plural(total, "клиент", "клиента", "клиентов")}'
    if full:
        kept = plural(full, 'вёл', 'вели', 'вели')
        head += f' · {full} {kept} дневник все 7 дней'
    lines = [f'<b>📋 Клиенты за неделю · {period_of(start, end)}</b>', head]
    if urgent:
        lines += section('🔴 Написать в первую очередь', urgent)
    else:
        lines += ['', '✅ Никому не нужно срочно писать.']
    if watch:
        lines += section('🟡 Присмотреться', watch)
    if good:
        lines += section('🟢 Можно похвалить', good)
    rest = total - len(urgent) - len(watch) - len(good)
    if rest and (urgent or watch):
        lines += ['', f'У остальных {rest} — ровная неделя.']
    markup = {'inline_keyboard': [[app_button('Мои клиенты', '/clients')]]}
    return Message(kind='coach_week', text='\n'.join(lines),
                   markup=markup, html=True)
