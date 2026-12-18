"""«Фокс в редакторе»: while a coach writes a day of a client's personal
program — the client's past weeks for the app's own checks (weights, the
jump on a lift, the week's load, how hard the client found it), and, on
a tap, Фокс's word on the day or a draft of the next week.

Фокс gets only workouts: the days' texts, what was done and the client's
«насколько тяжело» marks. Never notes, health or food."""

from aicoach import coach
from aicoach.models import AiUsage
from aicoach.programs import DAILY, LIMIT, TIMEOUT, LimitError, used_today

BACK_DAYS = 28  # how far back the editor looks
ASK_DAYS = 21   # how much of it Фокс reads

DAY = """ASSIST_DAY. Ты — Фокс, помощник тренера BFN. Тренер пишет
тренировку клиенту персональной программы. Тебе даны прошлые тренировки
этого клиента (что было в плане, что сделал, тяжесть по его ощущениям
1–10) и новый день. Оцени новый день:
- нагрузка против прошлых недель: скачок веса на упражнении (верх тела
  больше +5 % за неделю, низ больше +10 % — много), объём, тяжесть;
- что поправить конкретно: «Присед 5×5 75 кг → 72,5 кг», с причиной;
- если клиент отмечал тренировки тяжелее плана — скажи об этом.
Без воды, по-русски, до 5 пунктов. Ответ — строго JSON:
{"points": [{"title": "…", "text": "…", "fix": "строка как в плане или
пусто"}]}"""

WEEK = """ASSIST_WEEK. Ты — Фокс, помощник тренера BFN. По прошлым
тренировкам клиента персональной программы (план, что сделал, тяжесть
1–10) предложи следующую неделю: те же упражнения с разумным шагом
(верх тела +2,5–5 %, низ +5–10 % за неделю), а на 4-й неделе роста или
при тяжести выше плана — разгрузку (объём −30–40 %). Формат как у тренера:
«# День N · Тема» и строки упражнений. Ответ — строго JSON:
{"why": "1–2 предложения почему так", "text": "дни недели в формате"}"""


def days_before(program, day, back=BACK_DAYS):
    from programs.models import WorkoutLog

    days = list(program.days.filter(day__gte=max(day - back, 1),
                                    day__lt=day).order_by('day'))
    personal = getattr(program, 'personal', None)
    logs = {}
    if personal is not None:
        logs = {log.day_id: log for log in WorkoutLog.objects.filter(
            user=personal.client, day__in=days)}
    return days, logs


def history(program, day):
    """The editor's data: the client's days before `day` with what was
    done, and whose program it is."""

    from programs.access import day_date
    from programs.personal import enrollment_for
    from training.goals import goal_of
    from training.models import Project

    personal = program.personal
    enrollment = enrollment_for(personal)
    days, logs = days_before(program, day)
    goal = goal_of(Project.objects.filter(user=personal.client).first())
    return {
        'client': personal.client.username,
        'goal': goal,
        'days': [{
            'day': d.day,
            'date': day_date(enrollment, d.day),
            'title': d.title,
            'text': d.base,
            'effort': d.effort,
            'minutes': d.minutes,
            'log': ({'done_on': logs[d.pk].done_on,
                     'effort': logs[d.pk].effort,
                     'result': logs[d.pk].result}
                    if d.pk in logs else None),
        } for d in days],
    }


def brief(program, day, title, text):
    days, logs = days_before(program, day, ASK_DAYS)
    parts = []
    for d in days:
        log = logs.get(d.pk)
        done = ('не сделано' if log is None else
                f'сделано, тяжесть клиента {log.effort or "—"}'
                + (f', результат: {log.result}' if log.result else ''))
        parts.append(f'## День {d.day} · {d.title} (план тяжести '
                     f'{d.effort or "—"}, {done})\n{d.base}')
    past = '\n\n'.join(parts) or 'Прошлых тренировок нет.'
    head = f'Прошлые тренировки:\n{past}'[:LIMIT]
    if text is None:
        return head
    return f'{head}\n\nНовый день {day} · {title}:\n{text}'[:LIMIT * 2]


def ask(user, program, day, title, text, kind):
    """kind 'day' → {"points": […]}; 'week' → {"why", "text"}. None when
    the answer makes no sense."""

    if used_today(user) >= DAILY:
        raise LimitError
    week = kind == 'week'
    raw = coach.complete(
        user, AiUsage.Kind.PROGRAM, WEEK if week else DAY,
        [{'role': 'user',
          'content': brief(program, day, title, None if week else text)}],
        None, max_tokens=2500 if week else 700, timeout=TIMEOUT)
    data = coach.parse(raw)
    if not isinstance(data, dict):
        return None
    if week:
        draft = str(data.get('text') or '').strip()
        if not draft:
            return None
        return {'why': str(data.get('why') or '').strip()[:300],
                'text': draft[:LIMIT]}
    points = []
    for p in data.get('points') or []:
        if not isinstance(p, dict) or not str(p.get('title') or '').strip():
            continue
        points.append({'title': str(p['title']).strip()[:80],
                       'text': str(p.get('text') or '').strip()[:300],
                       'fix': str(p.get('fix') or '').strip()[:120]})
    return {'points': points[:5]} if points else None
