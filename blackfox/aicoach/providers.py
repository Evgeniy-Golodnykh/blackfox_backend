"""The AI service behind Фокс, chosen by settings.AI_PROVIDER.

  ''      — off: Фокс is hidden in the app (the default);
  'fake'  — a stand-in that answers from the brief by rules, for local
            work and tests; never for real clients;
  'openai'— OpenAI (ChatGPT), with AI_API_KEY; AI_MODEL picks the model
            and AI_BASE_URL a compatible gateway in front of it.

Every provider has `complete(system, messages, brief) → str`: the
system prompt, the conversation as [{'role': 'user'|'assistant',
'content': str}], and the brief (context.build) for the stand-in."""

import json
import logging
import re

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


class ProviderError(Exception):
    """The service failed or is not configured."""


class IncompleteResponseError(ProviderError):
    """Response exhausted the completion budget."""


def name():
    return (getattr(settings, 'AI_PROVIDER', '') or '').strip().lower()


def get():
    provider = name()
    if provider == 'fake':
        return FakeProvider()
    if provider == 'openai':
        if not getattr(settings, 'AI_API_KEY', ''):
            raise ProviderError('Нет ключа AI_API_KEY.')
        return OpenAIProvider()
    if not provider:
        raise ProviderError('Фокс выключен.')
    raise ProviderError(f'Неизвестный сервис ИИ: {provider}.')


def _figures(text, label):
    """The last «label 68/120» pair in the brief → (68, 120) or None."""

    found = re.findall(label + r' (\d+)/(\d+)', text)
    return tuple(map(int, found[-1])) if found else None


class FakeProvider:
    """Answers like Фокс would, from the brief's figures — so the app can
    be built and checked without a key. Clearly a stand-in: every reply
    is made by rules, not by a model."""

    @staticmethod
    def effort(text):
        """By rules: the heaviest % sets the effort, lines set minutes."""

        percents = [int(p) for p in re.findall(r'(\d{2,3})\s*%', text)]
        top = max(percents, default=70)
        effort = 9 if top >= 90 else 8 if top >= 85 else 7 if top >= 75 else 6
        items = len(re.findall(r'^\s*[•*-]', text, re.M))
        return {'effort': effort, 'minutes': min(120, 20 + items * 6),
                'why': f'Самый тяжёлый вес — {top}%, упражнений {items}.'}

    def assist(self, system, text):
        if system.startswith('ASSIST_WEEK.'):
            return {'why': 'Третья неделя роста — шаг поменьше, без '
                           'разгрузки.',
                    'text': '# День 1 · Сила\n• Присед 5×5 75 кг\n'
                            '• Жим лёжа 5×5 52,5 кг'}
        heavy = 'тяжесть клиента 8' in text or 'тяжесть клиента 9' in text
        points = [{'title': 'Шаг по приседу большой',
                   'text': 'Неделю назад 70 кг, теперь 80 — это +14 %. '
                           'Для низа тела хватит +5–10 %.',
                   'fix': 'Присед 5×5 75 кг'}]
        if heavy:
            points.append({'title': 'Клиенту было тяжелее плана',
                           'text': 'Две последние тренировки — 8 из 10 при '
                                   'плане 6. Добавлять пока рано.',
                           'fix': ''})
        return {'points': points}

    def tool(self, system, messages):
        """The answers of Фокс's one-shot jobs; None — a chat."""

        if system.startswith('SUMMARY.'):
            return {'summary': self.summary(system, messages[-1]['content'])}
        if system.startswith('EFFORT.'):
            return self.effort(messages[-1]['content'])
        if system.startswith('ASSIST_'):
            return self.assist(system, messages[-1]['content'])
        if system.startswith('LABS.'):
            return self.labs()
        if system.startswith('MEALS_'):
            return self.meals(system, messages[-1]['content'])
        return None

    @staticmethod
    def meals(system, content):
        """A plate of buckwheat, chicken and cucumber; a pack; a search."""

        if system.startswith('MEALS_SEARCH.'):
            return {'items': [
                {'ru': 'Гречка отварная', 'en': 'buckwheat groats cooked'},
                {'ru': 'Гречка сухая', 'en': 'buckwheat groats dry'},
                {'ru': 'Лапша соба', 'en': 'soba noodles cooked'}]}
        if system.startswith('MEALS_LABEL.'):
            return {'barcode': None, 'name': 'Творог 5%',
                    'per100': {'kcal': 121, 'protein': 17, 'fat': 5,
                               'carbs': 1.8, 'fiber': 0, 'sugar': 1.8},
                    'pack_grams': 200}
        if system.startswith('MEALS_TEXT.'):
            return {'fat': 'none', 'items': [
                {'ru': 'Яйца варёные, 2 шт', 'en': 'egg boiled',
                 'grams': 100, 'sure': True},
                {'ru': 'Тост', 'en': 'toast white bread', 'grams': 30,
                 'sure': True},
                {'ru': 'Кофе с молоком', 'en': 'coffee with milk',
                 'grams': 250, 'sure': True}]}
        return {'fat': 'tsp', 'items': [
            {'ru': 'Гречка отварная', 'en': 'buckwheat groats cooked',
             'grams': 180, 'sure': True},
            {'ru': 'Куриная грудка', 'en': 'chicken breast fried',
             'grams': 150, 'sure': False, 'pick': 0, 'options': [
                 {'ru': 'Жареная', 'en': 'chicken breast fried'},
                 {'ru': 'Отварная', 'en': 'chicken breast boiled'},
                 {'ru': 'Запечённая', 'en': 'chicken breast roasted'}]},
            {'ru': 'Огурец', 'en': 'cucumber', 'grams': 80, 'sure': True}]}

    @staticmethod
    def labs():
        """A read lab form, the same every time."""

        return {'lab': 'Инвитро', 'taken': '2026-12-08', 'rows': [
            {'name': 'Холестерин общий', 'key': 'chol', 'value': 6.7,
             'unit': 'ммоль/л', 'ref_low': None, 'ref_high': 5.2,
             'sure': True},
            {'name': 'Холестерин ЛПНП', 'key': 'ldl', 'value': 4.2,
             'unit': 'ммоль/л', 'ref_low': None, 'ref_high': 3.0,
             'sure': True},
            {'name': 'Ферритин', 'key': 'ferritin', 'value': 38,
             'unit': 'мкг/л', 'ref_low': 30, 'ref_high': 400, 'sure': True},
            {'name': 'Креатинин', 'key': 'creatinine', 'value': 89,
             'unit': 'мкмоль/л', 'ref_low': 62, 'ref_high': 106,
             'sure': False},
        ]}

    def complete(self, system, messages, brief=None, max_tokens=None,
                 timeout=None):
        tool = self.tool(system, messages)
        if tool is not None:
            return json.dumps(tool, ensure_ascii=False)
        if 'PROGRAM' in system:
            return json.dumps({'text': self.program(messages[-1]['content'])},
                              ensure_ascii=False)
        text = (brief or {}).get('text', '')
        name = (brief or {}).get('name') or ''
        last = messages[-1]['content'].lower() if messages else ''
        protein = _figures(text, 'белок')
        if 'PLAN' in system:
            return json.dumps(self.plan(name, protein, text),
                              ensure_ascii=False)
        if 'разбор динамики' in system or (
                'Разбор\nнедели' in system
                and (not messages or messages[-1]['role'] != 'user')):
            return json.dumps(self.dynamics(name, text), ensure_ascii=False)
        if not messages or messages[-1]['role'] != 'user':
            return json.dumps(self.opener(name, protein, text),
                              ensure_ascii=False)
        if any(w in last for w in ('попробую', 'договорились')):
            return json.dumps({
                'text': 'Договорились: **творог на завтрак** каждый день '
                        'неделю. Через неделю спрошу, как пошло.',
                'chips': ['Хорошо', 'А если не успею?'],
                'remember': [{'text': 'Завтракает в 8 утра',
                              'kind': 'routine'}],
                'agree': {'text': 'Творог на завтрак каждый день',
                          'days': 7},
                'handoff': None,
            }, ensure_ascii=False)
        asks_norm = any(w in last for w in ('калори', 'норм', 'подня',
                                            'добав'))
        if asks_norm and 'белок' not in last:
            return json.dumps({
                'text': 'Норму меняет тренер — я передам ему вопрос вместе '
                        'с цифрами. Пока попробуйте перенести часть калорий '
                        'с обеда на ужин.',
                'chips': ['Хорошо', 'Чем перекусить вечером?'],
                'remember': ['Вечером часто голоден(на)']
                if 'голод' in last else [],
                'handoff': 'Прошу пересмотреть норму калорий: вечером '
                           'голодно. ' + (
                               f'Белок в среднем {protein[0]} г из '
                               f'{protein[1]}.' if protein else ''),
            }, ensure_ascii=False)
        if 'белок' in last or 'съесть' in last or 'ужин' in last:
            left = max(protein[1] - protein[0], 0) if protein else 60
            return json.dumps({
                'text': f'До нормы белка сегодня **{left} г**. Проще всего '
                        'так:\n- творог 5% 200 г — **+34 г**\n- куриная '
                        'грудка 150 г к ужину — **+35 г**',
                'chips': ['А если без мяса?', 'Сколько это калорий?'],
                'remember': [], 'handoff': None,
            }, ensure_ascii=False)
        return json.dumps({
            'text': 'Понял. Держим курс: белок в каждый приём пищи и вода '
                    'в течение дня. Что-то ещё подсказать?',
            'chips': ['Что на ужин?', 'Как идёт неделя?'],
            'remember': [], 'handoff': None,
        }, ensure_ascii=False)

    @staticmethod
    def summary(system, talk):
        """The old summary plus the first words of each client line."""

        old = system.split('Прежняя сводка:', 1)[-1].strip()
        said = [line.split(': ', 1)[-1][:40] for line in talk.splitlines()
                if ' Клиент: ' in line]
        new = '- Клиент писал: ' + '; '.join(said) if said else ''
        old = '' if old == '(пока пусто)' else old
        return '\n'.join(p for p in (old, new) if p)

    @staticmethod
    def program(raw):
        """Every non-empty line as an exercise of one day — enough to
        show the flow without a model."""

        lines = [line.strip(' -•*\t') for line in raw.splitlines()]
        body = '\n'.join(f'• {line}' for line in lines if line)
        return f'# День 1 · Тренировка\n## Основная часть\n{body}'

    @staticmethod
    def dynamics(name, text):
        """The trend and the pace off the brief's «Динамика» lines."""

        trend = re.search(r'Вес по тренду сейчас ([\d,]+) кг; темп '
                          r'([−+]?[\d,]+) кг в неделю \(([\d,]+)%', text)
        if not trend:
            return {'text': '**Мало данных** для разбора: взвешивайтесь 3–4 '
                            'раза в неделю утром натощак и записывайте еду '
                            'каждый день.', 'chips': ['Хорошо'],
                    'remember': [], 'handoff': None}
        weight, pace, share = trend.groups()
        share_value = float(share.replace(',', '.'))
        verdict = ('в графике' if 0.25 <= share_value <= 1
                   else 'медленнее плана' if share_value < 0.25
                   else 'быстрее нормы')
        behind = re.search(r'весы отстают от расчёта на ([\d,]+) кг', text)
        hello = f'{name}, ' if name else ''
        body = (f'{hello}**{verdict}**: по тренду **{weight} кг**, темп '
                f'**{pace} кг в неделю** ({share}% веса).')
        if behind:
            body += (f' Весы отстают от расчёта на **{behind.group(1)} кг** '
                     '— проверьте, всё ли попадает в дневник: масло, '
                     'напитки, перекусы.')
        return {'text': body + '\n\nНа неделю: белок в каждый приём пищи '
                               'и взвешивание утром натощак.',
                'chips': ['Как ускорить?', 'Почему весы отстают?'],
                'remember': [], 'handoff': None}

    def opener(self, name, protein, text):
        hello = f'Привет, {name} 👋' if name else 'Привет 👋'
        body = (f'Вчера белок **{protein[0]} из {protein[1]} г**.'
                if protein else 'Загляните в дневник — внесём день вместе.')
        return {'text': f'{hello}\n\n{body} Как самочувствие сегодня?',
                'chips': ['Всё хорошо', 'Устал(а)', 'Чем добрать белок?'],
                'remember': [], 'handoff': None}

    def plan(self, name, protein, text):
        return {
            'greeting': f'Доброе утро, {name} 👋' if name else 'Доброе утро 👋',
            'yesterday': (f'Белок **{protein[0]} из {protein[1]} г**.'
                          if protein else 'Вчера дневник пустой.'),
            'fixes': [{'title': f'Белок {protein[0]} из {protein[1]} г',
                       'fix': 'Творог 200 г на ужин — +34 г белка.'}]
            if protein and protein[0] < protein[1] else [],
            'good': 'Вчера дневник заполнен.' if protein else '',
            'workout': None,
            'todo': ['Белок в каждый приём пищи.', 'Вода — 2 литра.',
                     'Сон с 23:00.'],
            'question': 'Как спалось?',
            'chips': ['Выспался(ась)', 'Плохо спал(а)', 'Что на завтрак?'],
        }


HINTS = {
    'invalid_api_key': 'Ключ не принят — проверьте секрет OPENAI_API_KEY.',
    'insufficient_quota': 'На балансе OpenAI нет денег (Billing) или '
                          'исчерпан месячный лимит ключа.',
    'model_not_found': 'Модель недоступна этому ключу или проекту.',
    'rate_limit_exceeded': 'Слишком много запросов сразу — подождать.',
}


class OpenAIProvider:
    """OpenAI's Chat Completions, answering in JSON. Only the system
    prompt (with the brief) and the conversation go out — never the
    client's e-mail, phone or questionnaire health answers. `usage` holds
    the last call's tokens, to count the month's spend."""

    TIMEOUT = 45

    def __init__(self):
        self.usage = None

    def complete(self, system, messages, brief=None, max_tokens=None,
                 timeout=None):
        base = (getattr(settings, 'AI_BASE_URL', '')
                or 'https://api.openai.com/v1').rstrip('/')
        body = {
            'model': settings.AI_MODEL,
            'messages': [{'role': 'system', 'content': system}] + [
                {'role': m['role'], 'content': m['content']}
                for m in messages],
            'response_format': {'type': 'json_object'},
            'max_completion_tokens': max_tokens or settings.AI_MAX_TOKENS,
        }
        reasoning = getattr(settings, 'AI_REASONING', '')
        if reasoning and reasoning != 'none':
            body['reasoning_effort'] = reasoning
        response = self.post(base, body, timeout)
        error = self.error_of(response)
        if error and error.get('param') == 'reasoning_effort':
            # A model without this setting: ask again without it.
            body.pop('reasoning_effort', None)
            response = self.post(base, body, timeout)
            error = self.error_of(response)
        if response.status_code != 200:
            code = (error or {}).get('code') or (error or {}).get('type')
            # The admins see why (to the Telegram alerts); never the body,
            # which may echo the request back.
            logger.error('Фокс: OpenAI отказал — %s %s%s. %s',
                         response.status_code, code or '',
                         f" ({error['param']})"
                         if (error or {}).get('param') else '',
                         HINTS.get(code, ''))
            raise ProviderError('Сервис ИИ не ответил.')
        try:
            data = response.json()
            text = data['choices'][0]['message']['content'] or ''
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise ProviderError('Непонятный ответ сервиса ИИ.') from error
        usage = data.get('usage') or {}
        self.usage = (
            int(usage.get('prompt_tokens') or 0),
            int(usage.get('completion_tokens') or 0),
        )
        if data['choices'][0].get('finish_reason') == 'length':
            logger.warning(
                'Фокс: ответ обрезан на лимите %s токенов',
                body['max_completion_tokens'],
            )
            raise IncompleteResponseError('Ответ ИИ обрезан.')
        if not text.strip():
            raise ProviderError('Пустой ответ сервиса ИИ.')
        return text

    def post(self, base, body, timeout=None):
        try:
            return requests.post(
                f'{base}/chat/completions', json=body,
                timeout=timeout or self.TIMEOUT,
                headers={'Authorization': f'Bearer {settings.AI_API_KEY}'})
        except requests.RequestException as error:
            logger.error('Фокс: OpenAI недоступен — %s',
                         type(error).__name__)
            raise ProviderError('Сервис ИИ недоступен.') from error

    @staticmethod
    def error_of(response):
        """OpenAI's {'code', 'type', 'param'} of a failed call, or None."""

        if response.status_code == 200:
            return None
        try:
            error = response.json().get('error') or {}
        except (ValueError, AttributeError):
            return {}
        return {k: error.get(k) for k in ('code', 'type', 'param')}
