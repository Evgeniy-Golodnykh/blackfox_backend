"""«Оформить с Фоксом»: a coach's program, written any way (a table
pasted from a document, notes, a message), turned into the import
template (the same files the app offers to download). The coach sees
the parsed preview and saves as usual — nothing is saved here.

The app sends a long program in parts (a week or two each), so one call
stays well under the server's 60 seconds."""

import json
from pathlib import Path

from django.utils import timezone

from aicoach import coach
from aicoach.models import AiUsage

TEMPLATES = Path(__file__).resolve().parent / 'program_templates'
LIMIT = 6000  # characters of one part
DAILY = 60  # parts a coach may send a day
MAX_TOKENS = 6000
TIMEOUT = 50

PROGRAM = """PROGRAM. Ты — Фокс, помощник тренера BFN. Тренер прислал
тренировочную программу в произвольном виде. Перепиши её строго в
формате шаблона ниже, чтобы её можно было загрузить в приложение.

Правила:
- Сохрани всё содержание тренера: упражнения, подходы, повторы, веса,
время, темп, отдых, заметки. Ничего не придумывай и не добавляй от
себя; не меняй цифры.
- Каждая тренировка начинается строкой {day_rule}
- Если у тренера есть варианты для новичков/продвинутых — оформи их
как «=== Лёгкий» и «=== Сложный»; если нет — только базовый вариант.
- Разделы — «## Разминка», «## Основная часть», «## Заминка» и т. п.,
раунды и подходы — строкой с двоеточием в конце, упражнения — с «• ».
- Строки «//» (пояснения шаблона) в ответ не включай.
- Если в тексте нет тренировок, верни пустой text.

Ответ — строго JSON: {{"text": "программа в формате шаблона"}}

Шаблон:
{template}"""

CALENDAR_DAY = """с датой: «# 01.12 · Тема» (день.месяц;
год {year}, если тренер его не указал). Если у тренера дни недели без
дат, ставь даты подряд с {start}: понедельник — ближайший к этой дате."""

ONCE_DAY = """«# День N · Тема», где N — номер дня от старта
(день 1 — первый день программы, день 8 — через неделю). Если у тренера
«неделя 2, тренировка 1», считай дни подряд: неделя 2 начинается с
дня 8."""


class LimitError(Exception):
    """The day's parts are used up."""


def used_today(user):
    start = timezone.now().replace(hour=0, minute=0, second=0,
                                   microsecond=0)
    return AiUsage.objects.filter(user=user, kind=AiUsage.Kind.PROGRAM,
                                  created_at__gte=start).count()


def system_for(program):
    from programs.access import is_calendar, schedule_of

    if is_calendar(program):
        starts = schedule_of(program).starts_on
        rule = CALENDAR_DAY.format(year=starts.year,
                                   start=starts.strftime('%d.%m.%Y'))
        template = (TEMPLATES / 'calendar.txt').read_text(encoding='utf-8')
    else:
        rule = ONCE_DAY
        template = (TEMPLATES / 'once.txt').read_text(encoding='utf-8')
    return PROGRAM.format(day_rule=rule, template=template)


def format_part(user, program, text):
    """One part of the coach's text → the template's text."""

    if used_today(user) >= DAILY:
        raise LimitError
    raw = coach.complete(user, AiUsage.Kind.PROGRAM, system_for(program),
                         [{'role': 'user', 'content': text[:LIMIT]}], None,
                         max_tokens=MAX_TOKENS, timeout=TIMEOUT)
    try:
        data = json.loads(raw)
    except ValueError:
        data = coach.parse(raw)
    return str(data.get('text') or '').strip() if isinstance(
        data, dict) else ''
