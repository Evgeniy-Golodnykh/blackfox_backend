"""Фокс's work: the day's opener, answers, the day's plan, what he
remembers and the questions he hands to the live coach.

The AI service answers in JSON (see SYSTEM); anything else is taken as
plain text, so a sloppy answer still reads well."""

import json
import re

from django.db import transaction
from django.utils import timezone

from aicoach import context, providers
from aicoach.models import (
    AiHandoff, AiMemory, AiMessage, AiPlan, AiUsage)

# Client messages a day.
DAILY_LIMIT = 10  # when AI_LIMITS does not name the tariff
TARIFFS = {
    'free': 'Бесплатно',
    'program': 'Программа',
    'coach': 'С тренером',
}
HISTORY = 20
MEMORY_LIMIT = 30
CHIPS = 3
CHIP_LENGTH = 40

SYSTEM = """Ты — Фокс, AI-коуч по питанию в приложении BFN (Black Fox
Nutrition). Говоришь по-русски, на «вы», тепло и коротко: 2–5
предложений, без воды и без канцелярита. Опирайся только на цифры
клиента ниже; не выдумывай данные. Числа и главное выделяй **жирным**.

Правила:
- Ты помощник живого тренера, а не замена ему. Нормы калорий и БЖУ,
план, цель и программу меняет только тренер. Если клиент просит их
изменить или вопрос требует решения тренера — дай безопасный совет на
сегодня и предложи передать вопрос тренеру (поле handoff: 1–2
предложения от лица клиента с его цифрами).
- Если тренера нет, handoff не предлагай.
- Вопросы о болезнях, лекарствах, симптомах, беременности — не
советуй, мягко отправь к врачу.
- Не советуй голодание, жёсткие ограничения, дефицит больше 20% и
снижение веса быстрее 1% в неделю.
- Динамику веса оценивай по тренду, темпу и средним по неделям из
раздела «Динамика», а не по одному взвешиванию: за день вес скачет на
0,5–1,5 кг из-за воды, соли и цикла. Цифры тренда, прогноза и срока
бери только оттуда и называй их «примерно».
- Темп к цели: меньше 0,25% веса в неделю — медленно; 0,25–1% — в
графике; больше 1% — слишком быстро, посоветуй не ужимать еду сильнее.
«Вес стоит» — тренд почти не меняется 3 недели и дольше.
- Если весы отстают от расчёта больше чем на 1 кг — скорее всего, не
вся еда записана (масло, напитки, перекусы, «на глаз») или часы
завышают расход; предложи проверить точность дневника. Если вес стоит
3+ недели при записанном дефиците — сначала точность дневника, затем
предложи обсудить с тренером.
- Мало данных (меньше 4 дней в дневнике за неделю или редкие
взвешивания) — честно скажи, что выводы неточные, и попроси
взвешиваться 3–4 раза в неделю утром натощак.
{training}{careful}
Ответ — строго JSON без пояснений:
{{"text": "ответ", "chips": ["до 3 коротких ответов клиента, до 40
знаков"], "remember": ["новые устойчивые факты о клиенте, если он их
сообщил: предпочтения, режим, ограничения; иначе пусто"], "handoff":
"текст тренеру или null"}}

Данные клиента:
{brief}"""

NO_TRAINING = """- Ты помогаешь только с питанием, дневником и весом.
Тренировки не разбирай и не составляй: на такие вопросы коротко
ответь, что их ведёт
тренер или программа, и верни разговор к питанию.
"""

CAREFUL = """- У клиента есть особенности здоровья или пищевого поведения.
Не обсуждай дефицит, «срывы» и ограничения, не хвали за недоедание;
поддерживай регулярное питание и чаще предлагай обсудить план с
тренером."""

OPENER = """Напиши первое сообщение дня, как будто ты сам заметил
главное: одна фраза-приветствие по имени, затем 1–2 факта из вчерашних
цифр (что хорошо и что подтянуть) и один вопрос клиенту. chips —
варианты ответа на этот вопрос."""

WEEK_REVIEW = """Сегодня понедельник: первое сообщение дня — «Разбор
недели». Приветствие по имени, затем вердикт по прошлой неделе
одним жирным словом-сочетанием: **в графике**, **медленнее плана**,
**быстрее нормы**, **вес стоит** или **мало данных**. Дальше 2–3 факта
с цифрами из «Динамики» и «По неделям» (темп, вес неделя к неделе,
дни в дневнике, калории и белок к норме, расчёт против весов) и 2
конкретные рекомендации на эту неделю. 4–7 предложений, в конце
вопрос. chips — варианты ответа."""

DYNAMICS_ASK = 'Разбери мою динамику'
DYNAMICS = """Клиент просит разбор динамики. Начни с вердикта одним
жирным сочетанием: **в графике**, **медленнее плана**, **быстрее
нормы**, **вес стоит** или **мало данных**. Затем 3–4 факта с цифрами
из «Динамики» и «По неделям»: вес по тренду и темп, изменение неделя к
неделе, прогноз и срок цели, расчёт против весов, дни в дневнике,
калории и белок к норме. Закончи 2–3 конкретными рекомендациями на
неделю. Здесь можно длиннее: до 8 предложений, можно короткий список."""

PLAN = """PLAN. Составь «План на день». Строго JSON:
{{"greeting": "приветствие по имени", "yesterday": "1–2 предложения об
итогах вчера с цифрами", "workout": {workout},
"todo": ["2–3 конкретных пункта на сегодня"], "question":
"короткий вопрос клиенту", "chips": ["до 3 ответов"]}}

Данные клиента:
{brief}
{careful}"""


class LimitError(Exception):
    """The day's messages are used up."""


def enabled_for(user):
    from django.conf import settings

    if not providers.name() or user.role != 'user':
        return False
    beta = [u.strip().lower() for u in getattr(
        settings, 'AI_BETA_USERS', '').split(',') if u.strip()]
    return (not beta or user.username.lower() in beta
            or (user.email or '').lower() in beta)


def today_of(user):
    from course.progress import local_today

    return local_today(user)


def day_start(user):
    from course.progress import zone_of

    now = timezone.now().astimezone(zone_of(user))
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def tariff_of(user):
    """'coach' — has a live coach; 'program' — a paid program open
    today; 'free' — neither."""

    from programs.access import has_paid, is_free
    from programs.models import ProgramEnrollment

    if context.coach_line(user)[0] is not None:
        return 'coach'
    today = today_of(user)
    for enrollment in ProgramEnrollment.objects.filter(
            user=user).select_related('program'):
        if not is_free(enrollment.program) and has_paid(enrollment, today):
            return 'program'
    return 'free'


def limits():
    """AI_LIMITS «free:5,program:15,coach:30» → {'free': 5, …}."""

    from django.conf import settings

    found = {}
    for part in (getattr(settings, 'AI_LIMITS', '') or '').split(','):
        key, _, value = part.partition(':')
        if key.strip() and value.strip().isdigit():
            found[key.strip()] = int(value)
    return found


def limit_for(user):
    return limits().get(tariff_of(user), DAILY_LIMIT)


def left_today(user, limit=None):
    used = AiMessage.objects.filter(
        user=user, role=AiMessage.Role.USER,
        created_at__gte=day_start(user)).count()
    return max((limit_for(user) if limit is None else limit) - used, 0)


def month_spend():
    from django.db.models import Sum

    start = timezone.now().replace(day=1, hour=0, minute=0, second=0,
                                   microsecond=0)
    total = AiUsage.objects.filter(created_at__gte=start).aggregate(
        total=Sum('cost_usd'))['total']
    return float(total or 0)


def over_budget():
    from django.conf import settings

    budget = float(getattr(settings, 'AI_MONTHLY_BUDGET_USD', 0) or 0)
    return budget > 0 and month_spend() >= budget


def complete(user, kind, system, messages, brief, **options):
    """One call to the service, under the month's budget; its tokens and
    cost are written down."""

    if over_budget():
        raise providers.ProviderError('Бюджет ИИ на месяц исчерпан.')
    provider = providers.get()
    try:
        return provider.complete(system, messages, brief, **options)
    finally:
        record(user, kind, getattr(provider, 'usage', None))


def record(user, kind, usage):
    from django.conf import settings

    if usage:
        tokens_in, tokens_out = usage
        cost = (tokens_in * settings.AI_PRICE_IN
                + tokens_out * settings.AI_PRICE_OUT) / 1_000_000
        AiUsage.objects.create(
            user=user, kind=kind, model=getattr(settings, 'AI_MODEL', ''),
            tokens_in=tokens_in, tokens_out=tokens_out,
            cost_usd=round(cost, 6))


def parse(raw):
    """The service's answer → dict; a plain-text answer becomes the text."""

    raw = (raw or '').strip()
    match = re.search(r'\{.*\}', raw, re.S)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
    return {'text': raw}


def clean_chips(chips):
    out = []
    for chip in chips if isinstance(chips, list) else []:
        chip = str(chip).strip()
        if chip and len(chip) <= CHIP_LENGTH and chip not in out:
            out.append(chip)
    return out[:CHIPS]


def system_for(brief, template=SYSTEM):
    on = context.training()
    return template.format(
        brief=brief['text'],
        careful=CAREFUL if brief['careful'] else '',
        training='' if on else NO_TRAINING,
        workout=('"совет к сегодняшней тренировке или null"' if on
                 else 'null'))


def history(user):
    rows = list(AiMessage.objects.filter(user=user).order_by(
        '-created_at', '-id')[:HISTORY])[::-1]
    return [{'role': 'user' if m.role == AiMessage.Role.USER
             else 'assistant', 'content': m.text} for m in rows]


def remember(user, facts):
    if not isinstance(facts, list):
        return
    known = {t.lower()
             for t in user.ai_memory.values_list('text', flat=True)}
    for fact in facts:
        fact = str(fact).strip()[:200]
        if not fact or fact.lower() in known:
            continue
        if user.ai_memory.count() >= MEMORY_LIMIT:
            user.ai_memory.order_by('created_at').filter(
                source=AiMemory.Source.CHAT).first().delete()
        AiMemory.objects.create(user=user, text=fact)
        known.add(fact.lower())


def coach_message(user, data, brief, opener=False):
    handoff = data.get('handoff') if brief['coach'] else None
    return AiMessage.objects.create(
        user=user, role=AiMessage.Role.COACH,
        text=str(data.get('text') or '').strip()[:4000] or 'Секунду, '
        'не расслышал. Повторите, пожалуйста?',
        chips=clean_chips(data.get('chips')),
        handoff=str(handoff).strip()[:600] if handoff else '',
        opener=opener)


def ensure_opener(user):
    """Фокс writes first once a day, when the client opens him."""

    if AiMessage.objects.filter(user=user, opener=True,
                                created_at__gte=day_start(user)).exists():
        return None
    today = today_of(user)
    brief = context.build(user, today)
    # Monday: the week's review — but not where weight talk may hurt.
    prompt = (WEEK_REVIEW if today.weekday() == 0 and brief['diary']
              and not brief['careful'] else OPENER)
    raw = complete(user, AiUsage.Kind.OPENER,
                   system_for(brief) + '\n\n' + prompt,
                   history(user)[-6:], brief)
    return coach_message(user, parse(raw), brief, opener=True)


def reply(user, text):
    if left_today(user) <= 0:
        raise LimitError
    text = str(text).strip()[:1000]
    line = AiMessage.objects.create(user=user, role=AiMessage.Role.USER,
                                    text=text)
    brief = context.build(user, today_of(user))
    try:
        system = system_for(brief)
        if (text.lower().startswith(DYNAMICS_ASK.lower())
                and brief['diary'] and not brief['careful']):
            system += '\n\n' + DYNAMICS
        raw = complete(user, AiUsage.Kind.REPLY, system, history(user),
                       brief)
    except providers.ProviderError:
        line.delete()  # unanswered: neither kept nor counted
        raise
    data = parse(raw)
    with transaction.atomic():
        remember(user, data.get('remember'))
        return coach_message(user, data, brief)


def plan(user):
    today = today_of(user)
    kept = AiPlan.objects.filter(user=user, date=today).first()
    if kept:
        return kept.data
    brief = context.build(user, today)
    raw = complete(user, AiUsage.Kind.PLAN, system_for(brief, PLAN), [],
                   brief)
    data = parse(raw)
    data = {
        'greeting': str(data.get('greeting') or 'Доброе утро 👋')[:120],
        'yesterday': str(data.get('yesterday') or data.get('text') or '')[
            :600],
        'workout': str(data['workout'])[:300]
        if data.get('workout') and context.training() else None,
        'todo': [str(t)[:200] for t in data.get('todo') or []][:3]
        if isinstance(data.get('todo'), list) else [],
        'question': str(data.get('question') or '')[:120],
        'chips': clean_chips(data.get('chips')),
    }
    AiPlan.objects.get_or_create(user=user, date=today,
                                 defaults={'data': data})
    return data


def insight(user):
    """«Фокс заметил»: the week's most important point — by rules, no AI."""

    from tgbot.situations import situations

    found = situations(user, today_of(user))
    if not found:
        return None
    topic, reason = found[0]
    titles = {
        'protein': 'Белка меньше нормы',
        'calories': 'Калорий больше нормы',
        'carbs': 'Много сахара',
        'fiber': 'Мало клетчатки',
        'weight': 'Скачок на весах',
        'plateau': 'Вес стоит',
        'sleep': 'Плохой сон',
        'habits': 'Высокий стресс',
        'counting': 'Дневник заполнен не каждый день',
    }
    asks = {
        'protein': 'Чем добрать белок?',
        'calories': 'Как уложиться в норму?',
        'weight': 'Почему скачет вес?',
        'plateau': 'Почему стоит вес?',
        'sleep': 'Как наладить сон?',
    }
    return {'topic': topic, 'title': titles.get(topic, 'Фокс заметил'),
            'text': reason, 'ask': asks.get(topic, 'Что с этим делать?')}


def send_to_coach(user, message, text):
    """The client sends the handoff (edited or not) to the live coach."""

    from coaching.access import coach_of
    from coaching.friends import short_name
    from tgbot import onboarding

    coach = coach_of(user)
    if coach is None:
        return None
    text = str(text).strip()[:600]

    def build(_coach):
        return (
            f'Вопрос от клиента {short_name(user)} через Фокса:\n\n'
            f'«{text}»',
            onboarding.keyboard([onboarding.web_app(
                'Открыть клиента', f'/clients/{user.username}')]),
        )

    onboarding.send_later(coach, build)
    return AiHandoff.objects.create(user=user, coach=coach, message=message,
                                    text=text)


def message_data(m):
    return {'id': m.id, 'role': m.role, 'text': m.text, 'chips': m.chips,
            'handoff': m.handoff or None,
            'handed': m.handoffs.exists() if m.handoff else False,
            'feedback': m.feedback, 'created_at': m.created_at}
