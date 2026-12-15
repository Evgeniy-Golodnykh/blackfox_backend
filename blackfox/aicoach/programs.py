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
- Тренер мог прислать таблицу: ячейки строки разделены « | », новый
лист начинается строкой «[Лист: …]». Разбери её по смыслу (столбцы —
дни, упражнения, подходы, веса, отдых) и перепиши тренировками.
- Строки «//» (пояснения шаблона) в ответ не включай.{extra}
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


PERSONAL_EXTRA = """
- Это персональная программа для одного клиента: у каждой тренировки
один вариант. Варианты «=== Лёгкий» и «=== Сложный» не делай — всё в
базовый."""


def system_for(program):
    from programs.access import is_calendar, personal_of, schedule_of
    from programs.models import ProgramEnrollment

    personal = personal_of(program)
    if personal is not None:
        # Dated days from the client's start, one version each.
        starts = ProgramEnrollment.objects.get(
            program=program, user=personal.client).started_on
        rule = CALENDAR_DAY.format(year=starts.year,
                                   start=starts.strftime('%d.%m.%Y'))
        template = (TEMPLATES / 'calendar.txt').read_text(encoding='utf-8')
        return PROGRAM.format(day_rule=rule, template=template,
                              extra=PERSONAL_EXTRA)
    if is_calendar(program):
        starts = schedule_of(program).starts_on
        rule = CALENDAR_DAY.format(year=starts.year,
                                   start=starts.strftime('%d.%m.%Y'))
        template = (TEMPLATES / 'calendar.txt').read_text(encoding='utf-8')
    else:
        rule = ONCE_DAY
        template = (TEMPLATES / 'once.txt').read_text(encoding='utf-8')
    return PROGRAM.format(day_rule=rule, template=template, extra='')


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


EFFORT = """EFFORT. Ты — Фокс, помощник тренера BFN. Оцени тренировку
из программы для клиента среднего уровня:
- effort — тяжесть по ощущениям, шкала RPE 1–10 (1 — прогулка, 5 —
нормально, 7 — тяжело, 9 — очень тяжело, 10 — на пределе). Учитывай
проценты от максимума, повторы, темп, время работы и отдых.
- minutes — сколько минут займёт вся тренировка с разминкой и отдыхом.
- why — почему так, до 80 символов, по-русски, без вступлений.

Ответ — строго JSON: {"effort": 7, "minutes": 60, "why": "…"}"""


def estimate_day(user, title, text):
    """A day's text (only the workout, nothing about anyone) →
    {"effort", "minutes", "why"} or None when the answer makes no sense."""

    if used_today(user) >= DAILY:
        raise LimitError
    raw = coach.complete(
        user, AiUsage.Kind.PROGRAM, EFFORT,
        [{'role': 'user', 'content': f'{title}\n\n{text}'[:LIMIT]}], None,
        max_tokens=300, timeout=TIMEOUT)
    data = coach.parse(raw)
    try:
        effort = int(data.get('effort'))
        minutes = int(data.get('minutes'))
    except (TypeError, ValueError, AttributeError):
        return None
    if not (1 <= effort <= 10 and 5 <= minutes <= 600):
        return None
    return {'effort': effort, 'minutes': minutes,
            'why': str(data.get('why') or '').strip()[:120]}
